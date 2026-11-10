"""libtorrent adapter.

Every libtorrent call runs on one dedicated thread, so request handlers can never
block on the engine. The session starts on first use: launching FrameFlow creates no
peer port and no DHT traffic until the user asks for a torrent operation.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import libtorrent as lt

from app import __version__
from app.core.logging import get_logger
from app.torrent.engine import (
    EngineDiagnostics,
    MetadataTimeoutError,
    ReadTimeoutError,
    TorrentEngineError,
    TorrentHandle,
    TorrentInfo,
    TorrentInput,
    TorrentStatus,
)
from app.torrent.parser import metadata_to_torrent_bytes
from app.torrent.pieces import FileGeometry, contiguous_bytes
from app.torrent.webseed import PiecePlan, WebSeedFetcher, plan_spans

log = get_logger(__name__)

METADATA_POLL_SECONDS = 0.25
READ_POLL_SECONDS = 0.05
PRIORITY_APPLY_SECONDS = 5.0
RESUME_SAVE_SECONDS = 5.0
NORMAL_PRIORITY = 4
# Priorities, highest first. libtorrent fetches higher tiers first. Within a tier the
# order is arbitrary, so the tiers keep the buffer filling close to playback order.
# (Sequential mode would order it, but with HTTP web seeds it overrides priorities,
# so a trailing MP4 index would never arrive.)
TOP_PRIORITY = 7  # what a read is waiting for, or an MP4 index, with deadlines
NEAR_PRIORITY = 6  # the next seconds after the playhead, and the container header
WINDOW_PRIORITY = 5  # the rest of the forward window and the rewind margin
STREAMING_RECONNECT_SECONDS = 2
WEB_SEED_REQUEST_BYTES = 512 * 1024
FILL_CONCURRENCY = 4
FILL_AHEAD_PIECES = 8
BACKGROUND_PRIORITY = 1
DONT_DOWNLOAD = 0


@dataclass(frozen=True, slots=True)
class EngineOptions:
    listen_host: str
    listen_port: int
    max_active: int
    max_metadata_bytes: int
    download_limit_kib: int
    upload_limit_kib: int
    enable_dht: bool
    enable_pex: bool
    enable_lsd: bool


class LibtorrentEngine:
    def __init__(self, options: EngineOptions, http: httpx.AsyncClient | None = None) -> None:
        self.options = options
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="libtorrent")
        self._session: Any = None
        self._handles: dict[str, Any] = {}
        self._http = http
        self._fetchers: dict[str, WebSeedFetcher] = {}
        self._url_seeds: dict[str, tuple[str, ...]] = {}
        self._filling: dict[str, set[int]] = {}
        self._fill_gate: dict[str, asyncio.Semaphore] = {}
        self._fill_tasks: set[asyncio.Task[None]] = set()

    async def _run[T](self, function: Callable[..., T], *args: Any) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._executor, function, *args)

    @staticmethod
    def _listen_interfaces(host: str, port: int) -> str:
        """Build the listen_interfaces string for libtorrent.

        Some builds (Debian's libtorrent 2.1) silently rewrite 0.0.0.0 to
        127.0.0.1. Work around it by expanding the wildcard to real IPs.
        """
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return f"{host}:{port}"
        if not addr.is_unspecified:
            return f"{host}:{port}"
        hostname = shutil.which("hostname")
        if hostname is None:
            return f"{host}:{port}"
        result = subprocess.run(  # noqa: S603  (fixed arguments, resolved binary)
            [hostname, "-I"], capture_output=True, text=True, timeout=5, check=False
        )
        ips = result.stdout.strip().split() if result.returncode == 0 else []
        v4 = [ip for ip in ips if ":" not in ip]
        if not v4:
            return f"{host}:{port}"
        return ",".join(f"{ip}:{port}" for ip in v4)

    def _ensure_session(self) -> Any:
        if self._session is None:
            o = self.options
            self._session = lt.session(
                {
                    "listen_interfaces": self._listen_interfaces(o.listen_host, o.listen_port),
                    "user_agent": f"FrameFlow/{__version__}",
                    "enable_dht": o.enable_dht,
                    "enable_lsd": o.enable_lsd,
                    # FrameFlow never opens router ports on the user's behalf.
                    "enable_upnp": False,
                    "enable_natpmp": False,
                    "download_rate_limit": o.download_limit_kib * 1024,
                    "upload_rate_limit": o.upload_limit_kib * 1024,
                    "ssrf_mitigation": True,
                    "allow_idna": False,
                    "max_metadata_size": o.max_metadata_bytes,
                    # Streaming makes "finished" temporary: a seek can want new pieces after
                    # libtorrent has dropped seeds as redundant. Reconnect soon instead of
                    # after the default minute. (Keeping redundant connections instead
                    # stops HTTP web seeds that redirect, such as Internet Archive's.)
                    "min_reconnect_time": STREAMING_RECONNECT_SECONDS,
                    # Small web-seed requests let libtorrent's own picker honour
                    # priorities; at the 16 MiB default it fetches arbitrary runs.
                    "urlseed_max_request_bytes": WEB_SEED_REQUEST_BYTES,
                    "alert_mask": lt.alert.category_t.error_notification
                    | lt.alert.category_t.storage_notification,
                }
            )
            if o.enable_dht:
                for router in [
                    ("router.bittorrent.com", 6881),
                    ("router.utorrent.com", 6881),
                    ("dht.transmissionbt.com", 6881),
                    ("dht.libtorrent.org", 25401),
                ]:
                    self._session.add_dht_router(*router)
            log.info("torrent_session_started", listening=self._session.is_listening())
        return self._session

    def _handle(self, handle: TorrentHandle) -> Any:
        native = self._handles.get(handle.key)
        if native is None or not native.is_valid():
            raise TorrentEngineError("torrent_not_active", "This torrent is not active.")
        return native

    def _add(self, source: TorrentInput) -> TorrentHandle:
        existing = self._handles.get(source.key)
        if existing is not None and existing.is_valid():
            return TorrentHandle(source.key)
        if len(self._handles) >= self.options.max_active:
            raise TorrentEngineError(
                "torrent_sessions_full", "FrameFlow is already using its maximum torrent sessions."
            )
        if source.torrent_bytes is not None and source.resume_data is not None:
            params = lt.read_resume_data(source.resume_data)
            params.ti = lt.torrent_info(source.torrent_bytes)
        elif source.torrent_bytes is not None:
            params = lt.load_torrent_buffer(source.torrent_bytes)
        elif source.magnet_uri is not None:
            params = lt.parse_magnet_uri(source.magnet_uri)
        else:
            raise TorrentEngineError("invalid_torrent_input", "No torrent was provided.")
        source.save_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        params.save_path = str(source.save_path)
        self._url_seeds[source.key] = tuple(str(url) for url in params.url_seeds)
        flags = params.flags | lt.torrent_flags.default_dont_download
        flags &= ~lt.torrent_flags.auto_managed & ~lt.torrent_flags.paused
        if not self.options.enable_pex:
            flags |= lt.torrent_flags.disable_pex
        params.flags = flags
        self._handles[source.key] = self._ensure_session().add_torrent(params)
        return TorrentHandle(source.key)

    async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
        handle = await self._run(self._add, source)
        if source.web_seed_hosts and self._http is not None:
            self._fetchers[source.key] = WebSeedFetcher(self._http, source.web_seed_hosts)
            self._filling[source.key] = set()
            self._fill_gate[source.key] = asyncio.Semaphore(FILL_CONCURRENCY)
        return handle

    def fetcher(self, key: str) -> WebSeedFetcher | None:
        return self._fetchers.get(key)

    def _plans(self, handle: TorrentHandle, pieces: list[int]) -> tuple[list[PiecePlan], bool]:
        native = self._handle(handle)
        info = native.torrent_file()
        if info is None or not info.info_hashes().has_v1():
            return [], False
        layout = info.layout()
        files = [
            (layout.file_path(i), layout.file_offset(i), layout.file_size(i))
            for i in range(layout.num_files())
            if not layout.file_flags(i) & layout.flag_pad_file
        ]
        seeds = self._url_seeds.get(handle.key, ())
        plans = [
            PiecePlan(
                piece=piece,
                sha1=bytes(info.hash_for_piece(piece)),
                spans=plan_spans(piece, info.piece_length(), info.total_size(), files),
                seeds=seeds,
            )
            for piece in pieces
            if not native.have_piece(piece)
        ]
        return plans, layout.num_files() == 1

    def _add_piece(self, handle: TorrentHandle, piece: int, data: bytes) -> None:
        native = self._handles.get(handle.key)
        if native is not None and native.is_valid() and not native.have_piece(piece):
            native.add_piece(piece, data, 0)

    def _schedule_fill(self, handle: TorrentHandle, pieces: range) -> None:
        fetcher = self._fetchers.get(handle.key)
        if fetcher is None:
            return
        busy = self._filling[handle.key]
        wanted = [p for p in list(pieces)[:FILL_AHEAD_PIECES] if p not in busy]
        if not wanted:
            return
        busy.update(wanted)
        task = asyncio.create_task(self._fill(handle, fetcher, wanted))
        self._fill_tasks.add(task)
        task.add_done_callback(self._fill_tasks.discard)

    async def _fill(
        self, handle: TorrentHandle, fetcher: WebSeedFetcher, pieces: list[int]
    ) -> None:
        busy = self._filling.get(handle.key, set())
        gate = self._fill_gate[handle.key]
        try:
            plans, single_file = await self._run(self._plans, handle, pieces)

            async def one(plan: PiecePlan) -> None:
                async with gate:
                    data = await fetcher.fetch(plan, single_file)
                if data is not None and handle.key in self._handles:
                    await self._run(self._add_piece, handle, plan.piece, data)

            await asyncio.gather(*(one(plan) for plan in plans), return_exceptions=True)
        except TorrentEngineError:
            return
        finally:
            busy.difference_update(pieces)

    def _metadata(self, handle: TorrentHandle) -> bytes | None:
        native = self._handle(handle)
        status = native.status()
        if status.errc.value() != 0:
            raise TorrentEngineError("torrent_failed", "The torrent engine reported an error.")
        if not status.has_metadata:
            return None
        return metadata_to_torrent_bytes(bytes(native.torrent_file().info_section()))

    async def inspect_torrent(self, handle: TorrentHandle, timeout_seconds: float) -> TorrentInfo:
        deadline = time.monotonic() + timeout_seconds
        while True:
            data = await self._run(self._metadata, handle)
            if data is not None:
                return TorrentInfo(data)
            if time.monotonic() >= deadline:
                raise MetadataTimeoutError
            await asyncio.sleep(METADATA_POLL_SECONDS)

    def _select(self, handle: TorrentHandle, file_indices: list[int]) -> None:
        native = self._handle(handle)
        info = native.torrent_file()
        if info is None:
            raise TorrentEngineError("torrent_no_metadata", "Metadata is not available yet.")
        total = info.layout().num_files()
        if any(index < 0 or index >= total for index in file_indices):
            raise TorrentEngineError("invalid_file_index", "That file is not in this torrent.")
        wanted = set(file_indices)
        priorities = [
            NORMAL_PRIORITY if index in wanted else DONT_DOWNLOAD for index in range(total)
        ]
        native.prioritize_files(priorities)
        # File priorities apply asynchronously, and a later one would overwrite any piece
        # priorities set meanwhile, so wait until they have taken effect.
        deadline = time.monotonic() + PRIORITY_APPLY_SECONDS
        while list(native.get_file_priorities()) != priorities:
            if time.monotonic() > deadline:
                raise TorrentEngineError("torrent_busy", "The torrent engine did not respond.")
            time.sleep(0.01)

    async def select_files(self, handle: TorrentHandle, file_indices: list[int]) -> None:
        await self._run(self._select, handle, file_indices)

    def _status(self, handle: TorrentHandle) -> TorrentStatus:
        native = self._handle(handle)
        status = native.status()
        return TorrentStatus(
            state=str(status.state),
            has_metadata=status.has_metadata,
            progress=status.progress,
            total_done_bytes=status.total_done,
            download_rate=status.download_payload_rate,
            upload_rate=status.upload_payload_rate,
            peers=status.num_peers,
            seeds=status.num_seeds,
            paused=bool(status.flags & lt.torrent_flags.paused),
            error=None if status.errc.value() == 0 else "The torrent engine reported an error.",
        )

    async def get_status(self, handle: TorrentHandle) -> TorrentStatus:
        return await self._run(self._status, handle)

    def _pause(self, handle: TorrentHandle) -> None:
        self._handle(handle).pause()

    async def pause(self, handle: TorrentHandle) -> None:
        await self._run(self._pause, handle)

    def _resume(self, handle: TorrentHandle) -> None:
        self._handle(handle).resume()

    async def resume(self, handle: TorrentHandle) -> None:
        await self._run(self._resume, handle)

    def _save_resume(self, native: Any) -> bytes | None:
        if not native.status().has_metadata:
            return None
        session = self._ensure_session()
        native.save_resume_data()
        deadline = time.monotonic() + RESUME_SAVE_SECONDS
        while time.monotonic() < deadline:
            session.wait_for_alert(100)
            for alert in session.pop_alerts():
                if isinstance(alert, lt.save_resume_data_alert) and alert.handle == native:
                    return bytes(lt.write_resume_data_buf(alert.params))
                if isinstance(alert, lt.save_resume_data_failed_alert) and alert.handle == native:
                    return None
        return None

    def _remove(self, handle: TorrentHandle, delete_data: bool) -> bytes | None:
        self._fetchers.pop(handle.key, None)
        self._url_seeds.pop(handle.key, None)
        self._filling.pop(handle.key, None)
        self._fill_gate.pop(handle.key, None)
        native = self._handles.pop(handle.key, None)
        if native is None or not native.is_valid():
            return None
        resume = None if delete_data else self._save_resume(native)
        options = lt.session.delete_files if delete_data else 0
        self._ensure_session().remove_torrent(native, options)
        return resume

    async def remove(self, handle: TorrentHandle, *, delete_data: bool = False) -> bytes | None:
        return await self._run(self._remove, handle, delete_data)

    def _geometry(self, handle: TorrentHandle, file_index: int) -> FileGeometry:
        info = self._handle(handle).torrent_file()
        if info is None:
            raise TorrentEngineError("torrent_no_metadata", "Metadata is not available yet.")
        layout = info.layout()
        if not 0 <= file_index < layout.num_files():
            raise TorrentEngineError("invalid_file_index", "That file is not in this torrent.")
        return FileGeometry(
            file_index=file_index,
            offset=layout.file_offset(file_index),
            size=layout.file_size(file_index),
            piece_length=info.piece_length(),
            num_pieces=info.num_pieces(),
        )

    async def file_geometry(self, handle: TorrentHandle, file_index: int) -> FileGeometry:
        return await self._run(self._geometry, handle, file_index)

    def _file_path(self, handle: TorrentHandle, file_index: int) -> Path:
        native = self._handle(handle)
        relative = native.torrent_file().layout().file_path(file_index)
        root = Path(native.status().save_path).resolve()
        path: Path = (root / str(relative)).resolve()
        if not path.is_relative_to(root):
            raise TorrentEngineError("unsafe_torrent_path", "The file path is not safe.")
        return path

    async def local_path(self, handle: TorrentHandle, file_index: int) -> Path:
        return await self._run(self._file_path, handle, file_index)

    async def open_file_reader(
        self, handle: TorrentHandle, file_index: int
    ) -> LibtorrentFileReader:
        geometry = await self.file_geometry(handle, file_index)
        path = await self._run(self._file_path, handle, file_index)
        return LibtorrentFileReader(self, handle, geometry, path)

    def _have(self, handle: TorrentHandle, first: int, last: int) -> list[bool]:
        native = self._handle(handle)
        return [bool(native.have_piece(piece)) for piece in range(first, last + 1)]

    async def have_pieces(self, handle: TorrentHandle, first: int, last: int) -> list[bool]:
        return await self._run(self._have, handle, first, last)

    def _deadlines(self, handle: TorrentHandle, pieces: range, deadline_ms: int) -> None:
        native = self._handle(handle)
        for position, piece in enumerate(pieces):
            if not native.have_piece(piece):
                native.piece_priority(piece, TOP_PRIORITY)
                native.set_piece_deadline(piece, deadline_ms + position * 25)

    async def prioritize_range(
        self,
        handle: TorrentHandle,
        file_index: int,
        start_byte: int,
        end_byte: int,
        deadline_ms: int,
    ) -> None:
        geometry = await self.file_geometry(handle, file_index)
        pieces = geometry.pieces_for(start_byte, end_byte)
        await self._run(self._deadlines, handle, pieces, deadline_ms)
        self._schedule_fill(handle, pieces)

    def _window(
        self,
        handle: TorrentHandle,
        geometry: FileGeometry,
        tiers: list[tuple[range, int]],
    ) -> None:
        native = self._handle(handle)
        priorities = [DONT_DOWNLOAD] * geometry.num_pieces
        # The rest of the file stays wanted at the lowest priority. If nothing were
        # wanted, libtorrent would call the torrent finished and drop its seeds, and it
        # does not reconnect them when the playhead later needs more.
        for piece in range(geometry.first_piece, geometry.last_piece + 1):
            priorities[piece] = BACKGROUND_PRIORITY
        # Other selected files (a background download of the rest of a season pack)
        # keep downloading behind the playhead instead of being switched off.
        layout = native.torrent_file().layout()
        piece_length = geometry.piece_length
        for index, file_priority in enumerate(native.get_file_priorities()):
            size = layout.file_size(index)
            if file_priority <= DONT_DOWNLOAD or size <= 0 or index == geometry.file_index:
                continue
            offset = layout.file_offset(index)
            for piece in range(offset // piece_length, (offset + size - 1) // piece_length + 1):
                priorities[piece] = max(priorities[piece], BACKGROUND_PRIORITY)
        for span, priority in tiers:
            for piece in span:
                priorities[piece] = max(priorities[piece], priority)
        for piece in range(geometry.num_pieces):
            # Keep pieces that a read is already waiting on above the window.
            if native.piece_priority(piece) == TOP_PRIORITY and not native.have_piece(piece):
                priorities[piece] = TOP_PRIORITY
        native.prioritize_pieces(priorities)

    async def set_sequential_window(
        self,
        handle: TorrentHandle,
        file_index: int,
        start_byte: int,
        window_bytes: int,
        *,
        backward_bytes: int = 0,
        near_bytes: int = 0,
        pinned: tuple[tuple[int, int], ...] = (),
    ) -> None:
        """Keeps the playhead's pieces urgent, and the rest of the file at low priority."""
        geometry = await self.file_geometry(handle, file_index)
        tiers = [
            (
                geometry.pieces_for(start_byte - backward_bytes, start_byte + window_bytes),
                WINDOW_PRIORITY,
            ),
            *((geometry.pieces_for(first, last), NEAR_PRIORITY) for first, last in pinned),
        ]
        if near_bytes > 0:
            tiers.append((geometry.pieces_for(start_byte, start_byte + near_bytes), NEAR_PRIORITY))
        await self._run(self._window, handle, geometry, tiers)

    async def clear_deadlines(self, handle: TorrentHandle) -> None:
        await self._run(lambda: self._handle(handle).clear_piece_deadlines())

    async def available_bytes(
        self, handle: TorrentHandle, file_index: int, offset: int, limit: int
    ) -> int:
        geometry = await self.file_geometry(handle, file_index)
        if offset >= geometry.size:
            return 0
        last = geometry.piece_at(offset + max(limit, 1) - 1)
        have = await self.have_pieces(handle, geometry.piece_at(offset), last)
        return contiguous_bytes(geometry, offset, have, limit)

    def is_active(self, key: str) -> bool:
        return key in self._handles

    def _diagnostics(self) -> EngineDiagnostics:
        session = self._session
        return EngineDiagnostics(
            version=lt.__version__,
            running=session is not None,
            listening=bool(session and session.is_listening()),
            listen_port=session.listen_port() if session else None,
            active_torrents=len(self._handles),
        )

    async def diagnostics(self) -> EngineDiagnostics:
        return await self._run(self._diagnostics)

    def connect_peer(self, handle: TorrentHandle, host: str, port: int) -> None:
        """Dials a known peer. Used by the deterministic local swarm in tests."""
        self._handle(handle).connect_peer((host, port))

    def _close(self) -> None:
        self._handles.clear()
        if self._session is not None:
            self._session.pause()
            self._session = None

    async def close(self) -> None:
        for task in self._fill_tasks:
            task.cancel()
        await asyncio.gather(*self._fill_tasks, return_exceptions=True)
        await self._run(self._close)
        self._executor.shutdown(wait=True)


class LibtorrentFileReader:
    """Reads one file, waiting only for the pieces each read needs.

    Bytes are read from disk only after libtorrent has verified their pieces, and only
    for a file with a non-zero priority, so the data is in the file and not a part file.
    """

    def __init__(
        self,
        engine: LibtorrentEngine,
        handle: TorrentHandle,
        geometry: FileGeometry,
        path: Path,
    ) -> None:
        self._engine = engine
        self._handle = handle
        self._geometry = geometry
        self._path = path
        self._fd: int | None = None
        self._closed = False
        # Guards the descriptor: a closed number can be reused for another file.
        self._fd_lock = threading.Lock()
        self._waiting = 0

    @property
    def size(self) -> int:
        return self._geometry.size

    @property
    def waiting(self) -> bool:
        return self._waiting > 0

    async def _wait_for(self, start: int, end: int, timeout_seconds: float) -> None:
        pieces = self._geometry.pieces_for(start, end)
        have = await self._engine.have_pieces(self._handle, pieces.start, pieces.stop - 1)
        if all(have):
            return
        self._waiting += 1
        try:
            await self._engine.prioritize_range(
                self._handle, self._geometry.file_index, start, end, 0
            )
            deadline = time.monotonic() + timeout_seconds
            retry_fill = time.monotonic() + 2
            while not all(have):
                if time.monotonic() >= retry_fill:
                    # A direct fetch may have failed: ask again for what is missing.
                    self._engine._schedule_fill(self._handle, pieces)
                    retry_fill = time.monotonic() + 2
                if self._closed:
                    raise TorrentEngineError("reader_closed", "Playback has stopped.")
                if time.monotonic() >= deadline:
                    raise ReadTimeoutError
                await asyncio.sleep(READ_POLL_SECONDS)
                have = await self._engine.have_pieces(self._handle, pieces.start, pieces.stop - 1)
        finally:
            self._waiting -= 1

    def _pread(self, offset: int, length: int) -> bytes:
        with self._fd_lock:
            if self._closed:
                raise TorrentEngineError("reader_closed", "Playback has stopped.")
            if self._fd is None:
                # O_NOFOLLOW refuses a symbolic link planted where the file should be.
                self._fd = os.open(self._path, os.O_RDONLY | os.O_NOFOLLOW)
            return os.pread(self._fd, length, offset)

    async def read(self, offset: int, length: int, timeout_seconds: float) -> bytes:
        if self._closed:
            raise TorrentEngineError("reader_closed", "Playback has stopped.")
        if offset < 0 or length <= 0 or offset >= self.size:
            return b""
        end = min(offset + length, self.size) - 1
        await self._wait_for(offset, end, timeout_seconds)
        return await asyncio.to_thread(self._pread, offset, end - offset + 1)

    def _close(self) -> None:
        with self._fd_lock:
            self._closed = True
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    async def close(self) -> None:
        await asyncio.to_thread(self._close)
