"""Playback sessions: from a selected file to bytes a browser can stream.

A session owns one torrent in the engine. A monitor loop keeps the pieces around the
playhead urgent, reports buffer health, and moves the session between buffering,
ready, and rebuffering. HTTP reads themselves request missing pieces with deadlines,
so a seek is served from the new position at once instead of waiting for the pieces
in between.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import secrets
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError
from app.core.logging import get_logger
from app.db.models import LOCAL_PROFILE_ID, Episode, MediaItem, PlaybackSession, TorrentFile
from app.domain.enums import SessionStatus
from app.domain.sources import Availability, ensure_startable
from app.media.formats import Format, Playability, format_for
from app.media.mp4 import HEADER_PROBE_BYTES, IndexLocation, locate_index
from app.media.probe import MediaInfo, ProbeError, probe_file
from app.media.subtitles import (
    MAX_SUBTITLE_BYTES,
    ExternalSubtitle,
    SubtitleError,
    match_subtitles,
    to_webvtt,
)
from app.services import progress as progress_service
from app.services.sources import SourceService, _write_private
from app.torrent.engine import (
    SeekableTorrentReader,
    TorrentEngine,
    TorrentEngineError,
    TorrentHandle,
    TorrentInput,
)
from app.torrent.pieces import FileGeometry, playback_window

log = get_logger(__name__)

ProbeState = Literal["pending", "running", "ready", "failed"]

MONITOR_SECONDS = 0.5
SWEEP_SECONDS = 30.0
CLOSE_WAIT_SECONDS = 5.0
HEAD_PIN_BYTES = 1024 * 1024  # container headers
TAIL_PIN_BYTES = 4 * 1024 * 1024  # an MP4 index or WebM cues often sit at the end
MIN_TAIL_PIN_BYTES = 256 * 1024
PLAUSIBLE_BYTE_RATE = (200_000 / 8, 150_000_000 / 8)  # 200 kbit/s to 150 Mbit/s
ACTIVITY_PERSIST_SECONDS = 30.0


@dataclass(slots=True)
class NetworkStats:
    peers: int = 0
    seeds: int = 0
    download_rate: int = 0
    upload_rate: int = 0
    downloaded_bytes: int = 0


@dataclass(slots=True)
class LiveSession:
    id: str
    token: str
    source_id: str
    source_name: str
    media_id: str
    episode_id: str | None
    file_id: str
    file_index: int
    file_name: str
    format: Format
    geometry: FileGeometry
    reader: SeekableTorrentReader
    byte_rate: float
    duration: float | None
    resume_position: float | None
    started_at: datetime
    status: SessionStatus = SessionStatus.STARTING
    message: str | None = None
    created: float = field(default_factory=time.monotonic)
    last_activity: float = field(default_factory=time.monotonic)
    persisted_activity: float = field(default_factory=time.monotonic)
    playhead: int = 0
    window: tuple[int, int] | None = None
    # For MP4s: None until known, then whether and where the index trails the media.
    index: IndexLocation | None = None
    index_checked: bool = False
    buffered_bytes: int = 0
    active_streams: int = 0
    streams_idle: asyncio.Event = field(default_factory=asyncio.Event)
    closing: bool = False
    network: NetworkStats = field(default_factory=NetworkStats)
    monitor: asyncio.Task[None] | None = None
    subtitles: tuple[ExternalSubtitle, ...] = ()
    info: MediaInfo | None = None
    probe_state: ProbeState = "pending"
    duration_from_browser: bool = False
    vtt: dict[str, str] = field(default_factory=dict)

    @property
    def handle(self) -> TorrentHandle:
        return TorrentHandle(self.source_id)

    @property
    def size(self) -> int:
        return self.geometry.size

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def stream_opened(self) -> None:
        self.active_streams += 1
        self.streams_idle.clear()

    def stream_closed(self) -> None:
        self.active_streams -= 1
        if self.active_streams == 0:
            self.streams_idle.set()


class PlaybackManager:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        engine: TorrentEngine,
        sources: SourceService,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.engine = engine
        self.sources = sources
        self.live: dict[str, LiveSession] = {}
        self._lock = asyncio.Lock()
        self._probes: set[asyncio.Task[None]] = set()
        self._sweeper: asyncio.Task[None] | None = None

    # Sizes derived from configured seconds and the current bitrate estimate.
    def startup_bytes(self, live: LiveSession) -> int:
        wanted = int(self.settings.playback_startup_buffer_seconds * live.byte_rate)
        return max(min(wanted, live.size - live.playhead), 0)

    def forward_bytes(self, live: LiveSession) -> int:
        return int(self.settings.playback_forward_buffer_seconds * live.byte_rate)

    def backward_bytes(self, live: LiveSession) -> int:
        return int(self.settings.playback_backward_buffer_seconds * live.byte_rate)

    def pinned(self, live: LiveSession) -> tuple[tuple[int, int], ...]:
        head = (0, min(HEAD_PIN_BYTES, live.size) - 1)
        if live.index is not None:
            if live.index.at_start:
                return (head,)
            return (head, (live.index.start, live.index.end))
        # Unknown layout: guess that an index or seek cues may sit at the end.
        tail = min(TAIL_PIN_BYTES, max(MIN_TAIL_PIN_BYTES, live.size // 50))
        return (head, (max(live.size - tail, 0), live.size - 1))

    @staticmethod
    def needs_index(live: LiveSession) -> bool:
        return live.format.extension in {"mp4", "m4v", "mov"}

    async def _check_index(self, live: LiveSession) -> None:
        """Reads the MP4 box headers once they arrive, to find the index exactly."""
        if live.index_checked or not self.needs_index(live):
            return
        probe = min(HEADER_PROBE_BYTES, live.size)
        if await self.engine.available_bytes(live.handle, live.file_index, 0, probe) < probe:
            return
        head = await live.reader.read(0, probe, 1.0)
        live.index = locate_index(head, live.size)
        live.index_checked = True
        if live.index is not None and not live.index.at_start:
            log.info("playback_index_at_end", session_id=live.id)
            # The browser cannot start until it has the index, so it goes first.
            await self.engine.prioritize_range(
                live.handle, live.file_index, live.index.start, live.index.end, 0
            )
        await self._apply_window(live, force=True)

    async def start(self) -> None:
        async with self.sessions() as session:
            await session.execute(
                update(PlaybackSession)
                .where(PlaybackSession.ended_at.is_(None))
                .values(status=SessionStatus.INTERRUPTED, ended_at=datetime.now(UTC))
            )
            await session.commit()
        self._sweeper = asyncio.create_task(self._sweep_loop())

    async def shutdown(self) -> None:
        if self._sweeper:
            self._sweeper.cancel()
        for task in self._probes:
            task.cancel()
        for live in list(self.live.values()):
            await self.close(live, delete_data=False)

    def get(self, session_id: str, token: str | None) -> LiveSession:
        live = self.live.get(session_id)
        # Unknown IDs and wrong tokens look the same, so IDs cannot be probed.
        if live is None or not token or not hmac.compare_digest(live.token, token):
            raise NotFoundError("session_not_found", "This playback session does not exist.")
        live.touch()
        return live

    async def _estimate_duration(self, media_id: str, episode_id: str | None) -> float | None:
        async with self.sessions() as session:
            if episode_id:
                episode = await session.get(Episode, episode_id)
                if episode and episode.runtime_seconds:
                    return float(episode.runtime_seconds)
            item = await session.get(MediaItem, media_id)
            if item and item.runtime_seconds and item.media_type != "series":
                return float(item.runtime_seconds)
        return None

    async def create(
        self,
        source_id: str,
        file_index: int,
        position_seconds: float | None = None,
        duration_hint: float | None = None,
    ) -> LiveSession:
        source = await self.sources.get(source_id)
        ensure_startable(self.sources.effective_state(source))
        if source.availability_status != Availability.READY:
            raise AppError("source_not_ready", "Inspect this source before playing it.", 409)
        if source.media_item_id is None:
            raise AppError("source_unmatched", "Match this source to a title first.", 409)
        file = next((f for f in source.files if f.torrent_file_index == file_index), None)
        if file is None or file.media_kind != "video":
            raise AppError("invalid_file", "That file can't be played.", 422)
        media_format = format_for(file.relative_path)
        if media_format.playability == Playability.NEEDS_TRANSCODE:
            raise AppError(
                "transcode_required",
                "This format needs conversion, which Lantern can't do yet.",
                415,
            )

        async with self._lock:
            for other in [s for s in self.live.values() if s.source_id == source_id]:
                await self.close(other, delete_data=False)
            if len(self.live) >= self.settings.torrent_max_active_sessions:
                raise AppError(
                    "playback_sessions_full",
                    "Too many videos are playing. Stop one and try again.",
                    409,
                )
            subtitles = match_subtitles(
                file.relative_path,
                [
                    (f.torrent_file_index, f.relative_path)
                    for f in source.files
                    if f.media_kind == "subtitle"
                ],
            )
            live = await self._open(
                source_id,
                source.display_name,
                source.media_item_id,
                file,
                source.provider_id,
                subtitles,
                position_seconds,
                duration_hint,
            )
            self.live[live.id] = live
        await self._persist_new(live)
        live.monitor = asyncio.create_task(self._monitor(live))
        log.info("playback_started", session_id=live.id, source_id=source_id)
        return live

    async def _open(
        self,
        source_id: str,
        source_name: str,
        media_id: str,
        file: TorrentFile,
        provider_id: str,
        subtitles: list[ExternalSubtitle],
        position_seconds: float | None,
        duration_hint: float | None,
    ) -> LiveSession:
        torrent_path = self.sources._torrent_path(source_id)
        resume_path = self._resume_path(source_id)
        cache = self.sources._cache_path(source_id)

        def load() -> tuple[bytes, bytes | None]:
            resume = resume_path.read_bytes() if resume_path.is_file() and cache.is_dir() else None
            return torrent_path.read_bytes(), resume

        try:
            torrent, resume = await asyncio.to_thread(load)
        except OSError as exc:
            raise AppError(
                "source_unusable", "This source's torrent file is missing.", 409
            ) from exc

        handle = TorrentHandle(source_id)
        try:
            await self.engine.add_torrent(
                TorrentInput(
                    source_id,
                    cache,
                    torrent_bytes=torrent,
                    resume_data=resume,
                    web_seed_hosts=self.sources.web_seed_hosts(provider_id),
                )
            )
            # The video plus its subtitle files, which are small: nothing else.
            await self.engine.select_files(
                handle, [file.torrent_file_index, *(s.file_index for s in subtitles)]
            )
            geometry = await self.engine.file_geometry(handle, file.torrent_file_index)
            reader = await self.engine.open_file_reader(handle, file.torrent_file_index)
        except TorrentEngineError as exc:
            if self.engine.is_active(source_id):
                await self.engine.remove(handle)
            status = 409 if exc.code == "torrent_sessions_full" else 503
            raise AppError(exc.code, exc.message, status) from exc

        # A switch knows the real duration already; otherwise estimate from metadata.
        duration = duration_hint or await self._estimate_duration(media_id, file.episode_id)
        byte_rate = self.initial_byte_rate(geometry.size, duration)
        if position_seconds is not None:
            resume_at: float | None = position_seconds  # a source switch keeps its place
        else:
            async with self.sessions() as session:
                resume_at = await progress_service.resume_position(
                    session, media_id, file.episode_id
                )
        live = LiveSession(
            id=str(uuid.uuid4()),
            token=secrets.token_urlsafe(32),
            source_id=source_id,
            source_name=source_name,
            media_id=media_id,
            episode_id=file.episode_id,
            file_id=file.id,
            file_index=file.torrent_file_index,
            file_name=PurePosixPath(file.relative_path).name,
            format=format_for(file.relative_path),
            geometry=geometry,
            reader=reader,
            byte_rate=max(byte_rate, 1.0),
            duration=duration,
            resume_position=resume_at,
            started_at=datetime.now(UTC),
            status=SessionStatus.BUFFERING,
            subtitles=tuple(subtitles),
        )
        live.streams_idle.set()
        live.playhead = min(int((resume_at or 0) * live.byte_rate), max(geometry.size - 1, 0))
        await self._apply_window(live, force=True)
        # The container header comes first: the browser reads it before anything else,
        # and for an MP4 it says where the index is.
        head_first, head_last = self.pinned(live)[0]
        await self.engine.prioritize_range(handle, live.file_index, head_first, head_last, 0)
        await self.engine.prioritize_range(
            handle, live.file_index, live.playhead, live.playhead + self.startup_bytes(live), 0
        )
        return live

    def initial_byte_rate(self, size: int, duration: float | None) -> float:
        """Bytes per second from metadata, when the result is plausible for video.

        A title's runtime can describe a different cut, or the file can be a sample.
        An implausible rate would make the buffer windows useless, so it is ignored
        until the browser reports the real duration.
        """
        default = self.settings.playback_default_bitrate_kbps * 1000 / 8
        if not duration:
            return default
        rate = size / duration
        return rate if PLAUSIBLE_BYTE_RATE[0] <= rate <= PLAUSIBLE_BYTE_RATE[1] else default

    def _resume_path(self, source_id: str) -> Path:
        return self.settings.torrent_state_dir / f"{source_id}.resume"

    async def _apply_window(self, live: LiveSession, *, force: bool = False) -> None:
        window = playback_window(
            live.geometry, live.playhead, self.forward_bytes(live), self.backward_bytes(live)
        )
        key = (window.first, window.last)
        if not force and key == live.window:
            return
        live.window = key
        await self.engine.set_sequential_window(
            live.handle,
            live.file_index,
            live.playhead,
            self.forward_bytes(live),
            backward_bytes=self.backward_bytes(live),
            near_bytes=self.startup_bytes(live),
            pinned=self.pinned(live),
        )

    async def _transition(
        self, live: LiveSession, status: SessionStatus, message: str | None = None
    ) -> None:
        if live.status == status and live.message == message:
            return
        log.info("playback_state", session_id=live.id, old=str(live.status), new=str(status))
        live.status, live.message = status, message
        await self._persist(live)

    async def _startup_ready(self, live: LiveSession) -> bool:
        """The startup buffer at the playhead, plus whatever the browser needs to begin.

        That is the header when resuming mid-file, and, for an MP4 whose index follows
        the media data, the index itself. A fast-start MP4 needs neither.
        """
        if live.buffered_bytes < self.startup_bytes(live):
            return False
        required: list[tuple[int, int]] = []
        if live.playhead > 0:
            required.append(self.pinned(live)[0])  # the header, when resuming mid-file
        if self.needs_index(live):
            if not live.index_checked:
                return False
            if live.index is not None and not live.index.at_start:
                required.append((live.index.start, live.index.end))
        for first, last in required:
            have = await self.engine.available_bytes(
                live.handle, live.file_index, first, last - first + 1
            )
            if have < last - first + 1:
                return False
        return True

    async def _tick(self, live: LiveSession) -> None:
        status = await self.engine.get_status(live.handle)
        live.network = NetworkStats(
            peers=status.peers,
            seeds=status.seeds,
            download_rate=status.download_rate,
            upload_rate=status.upload_rate,
            downloaded_bytes=status.total_done_bytes,
        )
        await self._check_index(live)
        await self._apply_window(live)
        live.buffered_bytes = await self.engine.available_bytes(
            live.handle, live.file_index, live.playhead, self.forward_bytes(live)
        )
        starting = live.status in {SessionStatus.BUFFERING, SessionStatus.UNAVAILABLE}
        if live.status == SessionStatus.READY and live.probe_state == "pending":
            live.probe_state = "running"
            task = asyncio.create_task(self._probe(live))
            self._probes.add(task)
            task.add_done_callback(self._probes.discard)
        if starting:
            if await self._startup_ready(live):
                await self._transition(live, SessionStatus.READY)
            elif time.monotonic() - live.created > self.settings.playback_startup_timeout_seconds:
                await self._transition(live, SessionStatus.UNAVAILABLE, self._why_slow(live))
        elif live.reader.waiting:
            await self._transition(
                live, SessionStatus.REBUFFERING, "Waiting for the next part of the video."
            )
        elif live.status == SessionStatus.REBUFFERING:
            await self._transition(live, SessionStatus.READY)
        if time.monotonic() - live.persisted_activity > ACTIVITY_PERSIST_SECONDS:
            await self._persist(live)

    async def _probe(self, live: LiveSession) -> None:
        """Discovers streams once the header (and any MP4 index) is on disk."""
        try:
            path = await self.engine.local_path(live.handle, live.file_index)
            info = await probe_file(self.settings.ffprobe_path, str(path))
        except (ProbeError, TorrentEngineError):
            live.probe_state = "failed"
            log.info("playback_probe_failed", session_id=live.id)
            return
        live.info = info
        live.probe_state = "ready"
        if info.duration and not live.duration_from_browser:
            live.duration = info.duration
            live.byte_rate = max(live.size / info.duration, 1.0)

    async def subtitle_vtt(self, live: LiveSession, subtitle_id: str) -> str:
        subtitle = next((s for s in live.subtitles if s.id == subtitle_id), None)
        if subtitle is None:
            raise NotFoundError("subtitle_not_found", "That subtitle track does not exist.")
        if subtitle_id in live.vtt:
            return live.vtt[subtitle_id]
        try:
            reader = await self.engine.open_file_reader(live.handle, subtitle.file_index)
            try:
                if reader.size > MAX_SUBTITLE_BYTES:
                    raise SubtitleError("The subtitle file is too large.")
                data = await reader.read(
                    0, reader.size, self.settings.playback_read_timeout_seconds
                )
            finally:
                await reader.close()
            text = await to_webvtt(self.settings.ffmpeg_path, data, subtitle.format)
        except SubtitleError as exc:
            raise AppError("subtitle_unreadable", str(exc), 422) from exc
        except TorrentEngineError as exc:
            raise AppError("subtitle_unavailable", exc.message, 503) from exc
        live.vtt[subtitle_id] = text
        return text

    async def switch(
        self, live: LiveSession, source_id: str, file_index: int, position_seconds: float
    ) -> LiveSession:
        """Opens another source at the same moment. The current one keeps playing.

        The player swaps to the new stream once it is ready, then stops the old session,
        so a failed switch never interrupts what was already playing.
        """
        if source_id == live.source_id and file_index == live.file_index:
            raise AppError("switch_same_source", "That source is already playing.", 409)
        if source_id == live.source_id:
            raise AppError(
                "switch_same_torrent",
                "Switching to another file of the same torrent is not supported.",
                409,
            )
        source = await self.sources.get(source_id)
        file = next((f for f in source.files if f.torrent_file_index == file_index), None)
        if source.media_item_id != live.media_id or file is None:
            raise AppError("switch_mismatch", "That source is for a different title.", 422)
        if file.episode_id != live.episode_id:
            raise AppError("switch_mismatch", "That file is a different episode.", 422)
        # The same title runs about as long in any source, so the duration the browser
        # reported carries over and places the new playhead accurately.
        return await self.create(
            source_id,
            file_index,
            position_seconds=position_seconds,
            duration_hint=live.duration if live.duration_from_browser or live.info else None,
        )

    @staticmethod
    def _why_slow(live: LiveSession) -> str:
        if live.network.peers == 0:
            return "No peers or web seeds are sharing this file right now."
        return "Peers are connected, but the video is arriving too slowly to start."

    async def _monitor(self, live: LiveSession) -> None:
        while not live.closing:
            try:
                await self._tick(live)
            except TorrentEngineError as exc:
                await self._transition(live, SessionStatus.ERROR, exc.message)
            except Exception:
                log.exception("playback_monitor_failed", session_id=live.id)
            await asyncio.sleep(MONITOR_SECONDS)

    async def on_read(self, live: LiveSession, start: int) -> None:
        """A range request outside the current window is a seek, so follow it now."""
        live.touch()
        if live.window is None:
            return
        first_byte, _ = live.geometry.piece_file_span(live.window[0])
        _, last_byte = live.geometry.piece_file_span(live.window[1])
        if start < first_byte or start >= last_byte:
            await self.reposition(live, start)

    async def reposition(self, live: LiveSession, byte: int) -> None:
        live.playhead = min(max(byte, 0), max(live.size - 1, 0))
        await self.engine.clear_deadlines(live.handle)
        await self._apply_window(live, force=True)
        await self.engine.prioritize_range(
            live.handle, live.file_index, live.playhead, live.playhead + self.startup_bytes(live), 0
        )

    async def seek(self, live: LiveSession, seconds: float) -> None:
        await self.reposition(live, int(seconds * live.byte_rate))

    async def report_progress(
        self, live: LiveSession, position: float, duration: float | None
    ) -> bool:
        if duration and duration > 0:
            # The browser knows the real duration, which beats any metadata estimate.
            live.duration_from_browser = True
            live.duration = duration
            live.byte_rate = max(live.size / duration, 1.0)
        live.playhead = min(int(position * live.byte_rate), max(live.size - 1, 0))
        async with self.sessions() as session:
            row = await progress_service.record_progress(
                session,
                media_id=live.media_id,
                episode_id=live.episode_id,
                position=position,
                duration=live.duration,
                threshold=self.settings.playback_watched_threshold,
            )
            watched = row.is_watched
            await session.execute(
                update(PlaybackSession)
                .where(PlaybackSession.id == live.id)
                .values(
                    current_position_seconds=position,
                    duration_seconds=live.duration,
                    last_activity_at=datetime.now(UTC),
                )
            )
            await session.commit()
        return watched

    async def close(self, live: LiveSession, *, delete_data: bool) -> None:
        if live.closing:
            return
        live.closing = True
        if live.monitor:
            live.monitor.cancel()
        # Closing the reader first fails any read waiting on a piece, so blocked streams
        # end promptly. Data is removed only once every stream has finished.
        await live.reader.close()
        if live.active_streams:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(live.streams_idle.wait(), CLOSE_WAIT_SECONDS)
        resume = None
        if self.engine.is_active(live.source_id):
            resume = await self.engine.remove(live.handle, delete_data=delete_data)
        resume_path = self._resume_path(live.source_id)
        if delete_data:
            cache = self.sources._cache_path(live.source_id)
            await asyncio.to_thread(shutil.rmtree, cache, True)
            resume_path.unlink(missing_ok=True)
        elif resume:
            await asyncio.to_thread(_write_private, resume_path, resume)
        live.status = SessionStatus.CLOSED
        self.live.pop(live.id, None)
        await self._persist(live, ended=True)
        log.info("playback_stopped", session_id=live.id, deleted_data=delete_data)

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            await self.sweep()

    async def sweep(self) -> None:
        idle = self.settings.playback_session_idle_seconds
        now = time.monotonic()
        for live in list(self.live.values()):
            if not live.active_streams and now - live.last_activity > idle:
                log.info("playback_expired", session_id=live.id)
                await self.close(live, delete_data=False)

    async def _persist_new(self, live: LiveSession) -> None:
        async with self.sessions() as session:
            session.add(
                PlaybackSession(
                    id=live.id,
                    profile_id=LOCAL_PROFILE_ID,
                    media_item_id=live.media_id,
                    media_source_id=live.source_id,
                    torrent_file_id=live.file_id,
                    episode_id=live.episode_id,
                    status=live.status,
                    started_at=live.started_at,
                    direct_play_or_transcode="direct",
                    duration_seconds=live.duration,
                )
            )
            await session.commit()

    async def _persist(self, live: LiveSession, *, ended: bool = False) -> None:
        live.persisted_activity = time.monotonic()
        values: dict[str, object] = {
            "status": live.status,
            "last_activity_at": datetime.now(UTC),
            "diagnostics_json": {
                "peers": live.network.peers,
                "download_rate": live.network.download_rate,
                "buffered_bytes": live.buffered_bytes,
                "message": live.message,
                "source_id": live.source_id,
            },
        }
        if ended:
            values["ended_at"] = datetime.now(UTC)
        async with self.sessions() as session:
            await session.execute(
                update(PlaybackSession).where(PlaybackSession.id == live.id).values(**values)
            )
            await session.commit()

    async def history(self, limit: int = 20) -> list[PlaybackSession]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(PlaybackSession).order_by(PlaybackSession.started_at.desc()).limit(limit)
            )
            return list(rows)
