"""libtorrent adapter.

Every libtorrent call runs on one dedicated thread, so request handlers can never
block on the engine. The session starts on first use: launching Lantern creates no
peer port and no DHT traffic until the user asks for a torrent operation.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import libtorrent as lt

from app import __version__
from app.core.logging import get_logger
from app.torrent.engine import (
    EngineDiagnostics,
    MetadataTimeoutError,
    TorrentEngineError,
    TorrentHandle,
    TorrentInfo,
    TorrentInput,
    TorrentStatus,
)
from app.torrent.parser import metadata_to_torrent_bytes

log = get_logger(__name__)

METADATA_POLL_SECONDS = 0.25
NORMAL_PRIORITY = 4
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
    def __init__(self, options: EngineOptions) -> None:
        self.options = options
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="libtorrent")
        self._session: Any = None
        self._handles: dict[str, Any] = {}

    async def _run[T](self, function: Callable[..., T], *args: Any) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._executor, function, *args)

    def _ensure_session(self) -> Any:
        if self._session is None:
            o = self.options
            self._session = lt.session(
                {
                    "listen_interfaces": f"{o.listen_host}:{o.listen_port}",
                    "user_agent": f"Lantern/{__version__}",
                    "enable_dht": o.enable_dht,
                    "enable_lsd": o.enable_lsd,
                    # Lantern never opens router ports on the user's behalf.
                    "enable_upnp": False,
                    "enable_natpmp": False,
                    "download_rate_limit": o.download_limit_kib * 1024,
                    "upload_rate_limit": o.upload_limit_kib * 1024,
                    "ssrf_mitigation": True,
                    "allow_idna": False,
                    "max_metadata_size": o.max_metadata_bytes,
                    "alert_mask": lt.alert.category_t.error_notification,
                }
            )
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
                "torrent_sessions_full", "Lantern is already using its maximum torrent sessions."
            )
        if source.torrent_bytes is not None:
            params = lt.load_torrent_buffer(source.torrent_bytes)
        elif source.magnet_uri is not None:
            params = lt.parse_magnet_uri(source.magnet_uri)
        else:
            raise TorrentEngineError("invalid_torrent_input", "No torrent was provided.")
        source.save_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        params.save_path = str(source.save_path)
        flags = params.flags | lt.torrent_flags.default_dont_download
        flags &= ~lt.torrent_flags.auto_managed & ~lt.torrent_flags.paused
        if not self.options.enable_pex:
            flags |= lt.torrent_flags.disable_pex
        params.flags = flags
        self._handles[source.key] = self._ensure_session().add_torrent(params)
        return TorrentHandle(source.key)

    async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
        return await self._run(self._add, source)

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
        native.prioritize_files(
            [NORMAL_PRIORITY if index in wanted else DONT_DOWNLOAD for index in range(total)]
        )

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

    def _remove(self, handle: TorrentHandle, delete_data: bool) -> None:
        native = self._handles.pop(handle.key, None)
        if native is not None and native.is_valid():
            options = lt.session.delete_files if delete_data else 0
            self._ensure_session().remove_torrent(native, options)

    async def remove(self, handle: TorrentHandle, *, delete_data: bool = False) -> None:
        await self._run(self._remove, handle, delete_data)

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
        await self._run(self._close)
        self._executor.shutdown(wait=True)
