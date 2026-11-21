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
from app.domain.sources import STARTABLE_STATES, Availability, ensure_startable
from app.media.capabilities import DirectPlay, direct_play
from app.media.formats import Format, Playability, format_for
from app.media.gateway import GatewayTarget, MediaGateway
from app.media.hls import (
    PROFILES,
    Profile,
    master_playlist,
    media_playlist,
    merge_webvtt,
    parse_segment_name,
    profiles_for,
    segment_count,
)
from app.media.mp4 import HEADER_PROBE_BYTES, IndexLocation, locate_index
from app.media.probe import MediaInfo, ProbeError, probe_file
from app.media.subtitles import (
    MAX_SUBTITLE_BYTES,
    ExternalSubtitle,
    SubtitleError,
    match_subtitles,
    to_webvtt,
)
from app.media.transcoder import TranscodeError, Transcoder
from app.services import library, series
from app.services import progress as progress_service
from app.services.cache import CacheManager
from app.services.sources import SourceService, _write_private
from app.torrent.engine import (
    SeekableTorrentReader,
    TorrentEngine,
    TorrentEngineError,
    TorrentHandle,
    TorrentInput,
)
from app.torrent.pieces import FileGeometry, downloaded_spans, playback_window

log = get_logger(__name__)

ProbeState = Literal["pending", "running", "ready", "failed"]
DeliveryMode = Literal["direct", "hls"]
DeliveryRequest = Literal["auto", "direct", "hls"]
DeliveryState = Literal["direct", "preparing", "ready", "failed"]
MAX_SUBTITLE_STREAMS = 8
# Downloaded ranges reported to the player. Enough for the seek bar to show the real
# shape of a part-filled file, few enough that a torrent with small pieces cannot
# make the status response large.
MAX_DOWNLOADED_SPANS = 64

MONITOR_SECONDS = 0.5
SWEEP_SECONDS = 30.0
CLOSE_WAIT_SECONDS = 5.0
HEAD_PIN_BYTES = 1024 * 1024  # container headers
TAIL_PIN_BYTES = 4 * 1024 * 1024  # an MP4 index or WebM cues often sit at the end
MIN_TAIL_PIN_BYTES = 256 * 1024
PLAUSIBLE_BYTE_RATE = (200_000 / 8, 150_000_000 / 8)  # 200 kbit/s to 150 Mbit/s
ACTIVITY_PERSIST_SECONDS = 30.0
CACHE_CHECK_SWEEPS = 10  # every five minutes


@dataclass(frozen=True, slots=True)
class NextEpisode:
    episode_id: str
    label: str
    title: str | None
    still_key: str | None
    source_id: str | None  # None when no usable source has this episode
    source_name: str | None
    file_index: int | None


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
    media_title: str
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
    selection_version: int = 0  # the source's file selection the window was applied over
    # For MP4s: None until known, then whether and where the index trails the media.
    index: IndexLocation | None = None
    index_checked: bool = False
    buffered_bytes: int = 0
    # Byte ranges of this file already on disk, for the seek bar. Several, because
    # the file arrives in priority tiers rather than in order.
    downloaded: tuple[tuple[int, int], ...] = ()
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
    delivery: DeliveryMode = "direct"
    profile: Profile | None = None
    audio_stream: int | None = None  # ordinal among audio streams, for conversion
    generation: int = 0
    transcoder: Transcoder | None = None
    gateway_key: str | None = None
    gateway_url: str | None = None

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
        cache: CacheManager | None = None,
    ) -> None:
        self.settings = settings
        self.cache = cache
        self._sweeps = 0
        self.sessions = sessions
        self.engine = engine
        self.sources = sources
        self.live: dict[str, LiveSession] = {}
        self._lock = asyncio.Lock()
        self._probes: set[asyncio.Task[None]] = set()
        self._sweeper: asyncio.Task[None] | None = None
        self.gateway = MediaGateway()

    def is_playing(self, source_id: str) -> bool:
        return any(s.source_id == source_id for s in self.live.values())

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
        # Converted segments belong to sessions, and none survive a restart.
        hls = self.settings.hls_dir
        if hls.is_dir():
            for leftover in hls.iterdir():
                await asyncio.to_thread(shutil.rmtree, leftover, True)
        await self.gateway.start()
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
        await self.gateway.stop()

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

    async def _media_title(self, media_id: str, episode_id: str | None) -> str:
        async with self.sessions() as session:
            item = await session.get(MediaItem, media_id)
            title = item.title if item else "Unknown"
            if episode_id and item:
                full = await library.get_item(session, media_id)
                episode = series.find(full, episode_id)
                if episode:
                    label = series.episode_label(episode)
                    if episode.title:
                        return f"{title} — {label}: {episode.title}"
                    return f"{title} — {label}"
        return title

    async def create(
        self,
        source_id: str,
        file_index: int,
        position_seconds: float | None = None,
        duration_hint: float | None = None,
        delivery: DeliveryRequest = "auto",
        profile: str | None = None,
        replacing: LiveSession | None = None,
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
        mode: DeliveryMode = "hls" if delivery == "hls" else "direct"
        if delivery == "auto" and media_format.playability == Playability.NEEDS_TRANSCODE:
            mode = "hls"
        if mode == "hls":
            self._ensure_transcoding_available()

        async with self._lock:
            for other in [s for s in self.live.values() if s.source_id == source_id]:
                await self.close(other, delete_data=False)
            if len(self.live) >= self.settings.torrent_max_active_sessions:
                raise AppError(
                    "playback_sessions_full",
                    "Too many videos are playing. Stop one and try again.",
                    409,
                )
            if mode == "hls":
                # A switch replaces its session, so that conversion does not count.
                self._ensure_conversion_slot(exclude=replacing)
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
            live.delivery = mode
            if mode == "hls":
                live.generation = 1
                live.profile = PROFILES.get(profile or "") or None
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
            # The video plus its subtitle files, which are small. A background download
            # of the same torrent keeps its own files selected too.
            await self.sources.claim_for_playback(
                source_id, [file.torrent_file_index, *(s.file_index for s in subtitles)]
            )
            geometry = await self.engine.file_geometry(handle, file.torrent_file_index)
            reader = await self.engine.open_file_reader(handle, file.torrent_file_index)
        except TorrentEngineError as exc:
            if not await self.sources.release_playback(source_id) and self.engine.is_active(
                source_id
            ):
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
        media_title = await self._media_title(media_id, file.episode_id)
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
            media_title=media_title,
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
        # A change of file selection (a download starting or stopping) resets piece
        # priorities, so the window goes back on even if the playhead hasn't moved.
        version = self.sources.selection_version(live.source_id)
        if not force and key == live.window and version == live.selection_version:
            return
        live.window = key
        live.selection_version = version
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
        live.downloaded = await self._downloaded(live)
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

    # --- conversion (HLS) --------------------------------------------------------

    def transcoding_available(self) -> bool:
        return (
            self.settings.transcode_enabled and shutil.which(self.settings.ffmpeg_path) is not None
        )

    def _ensure_transcoding_available(self) -> None:
        if not self.settings.transcode_enabled:
            raise AppError(
                "transcode_disabled",
                "This file needs conversion, which is turned off (TRANSCODE_ENABLED=false).",
                415,
            )
        if shutil.which(self.settings.ffmpeg_path) is None:
            raise AppError(
                "transcode_unavailable", "This file needs conversion, but FFmpeg is missing.", 415
            )

    def _ensure_conversion_slot(self, exclude: LiveSession | None = None) -> None:
        converting = [s for s in self.live.values() if s.delivery == "hls" and s is not exclude]
        if len(converting) >= self.settings.transcode_max_sessions:
            raise AppError(
                "transcode_busy",
                "Another video is already being converted. Stop it and try again.",
                409,
            )

    async def _downloaded(self, live: LiveSession) -> tuple[tuple[int, int], ...]:
        """Which parts of this file are on disk. One engine call per poll."""
        try:
            geometry = await self.engine.file_geometry(live.handle, live.file_index)
            have = await self.engine.have_pieces(
                live.handle, geometry.first_piece, geometry.last_piece
            )
        except TorrentEngineError:
            return live.downloaded  # a torrent being torn down; keep the last picture
        return downloaded_spans(geometry, have, MAX_DOWNLOADED_SPANS)

    def _hls_dir(self, live: LiveSession) -> Path:
        return self.settings.hls_dir / live.id

    def direct_play(self, live: LiveSession) -> DirectPlay | None:
        return direct_play(live.info, live.format) if live.info else None

    def profiles(self, live: LiveSession) -> list[Profile]:
        height = live.info.video.height if live.info and live.info.video else None
        return profiles_for(height, self.settings.transcode_max_profile)

    def default_profile(self, live: LiveSession) -> Profile:
        fitting = self.profiles(live)
        wanted = PROFILES[self.settings.transcode_default_profile]
        below = [p for p in fitting if p.height <= wanted.height]
        return below[0] if below else fitting[-1]

    def default_audio(self, live: LiveSession) -> int | None:
        audio = live.info.audio if live.info else ()
        if not audio:
            return None
        return next((i for i, a in enumerate(audio) if a.default), 0)

    def delivery_state(self, live: LiveSession) -> tuple[DeliveryState, str | None]:
        if live.delivery == "direct":
            return "direct", None
        if live.probe_state in {"pending", "running"}:
            return "preparing", None
        info = live.info
        if info is None:
            return "failed", "FrameFlow couldn't read this file's streams, so it can't convert it."
        if info.video is None:
            return "failed", "This file has no video stream to convert."
        if not info.duration:
            return "failed", "This file doesn't state its length, which conversion needs."
        if live.transcoder and live.transcoder.error:
            return "failed", live.transcoder.error
        return "ready", None

    async def set_delivery(
        self,
        live: LiveSession,
        mode: DeliveryMode,
        profile: str | None = None,
        audio_stream: int | None = None,
    ) -> None:
        """Changes how this session reaches the browser: the file itself, or HLS.

        Each change of profile or audio track starts a new generation, so segments
        from the old settings are never mixed into the new playlist.
        """
        if mode == "direct":
            if live.format.playability == Playability.NEEDS_TRANSCODE:
                raise AppError(
                    "direct_unsupported", "Browsers can't play this format directly.", 409
                )
            await self._stop_transcoder(live)
            live.delivery = "direct"
            live.profile = None
        else:
            self._ensure_transcoding_available()
            if live.delivery != "hls":
                self._ensure_conversion_slot(exclude=live)
            if profile is not None and profile not in {p.id for p in self.profiles(live)}:
                raise AppError("invalid_profile", "That quality is not available.", 422)
            audio_count = len(live.info.audio) if live.info else 0
            if audio_stream is not None and not 0 <= audio_stream < max(audio_count, 1):
                raise AppError("invalid_audio", "That audio track does not exist.", 422)
            await self._stop_transcoder(live)
            live.delivery = "hls"
            live.profile = PROFILES[profile] if profile else live.profile
            live.audio_stream = audio_stream if audio_stream is not None else live.audio_stream
            live.generation += 1
        log.info("playback_delivery", session_id=live.id, mode=live.delivery)
        async with self.sessions() as session:
            await session.execute(
                update(PlaybackSession)
                .where(PlaybackSession.id == live.id)
                .values(
                    direct_play_or_transcode=live.delivery,
                    transcode_profile=live.profile.id if live.profile else None,
                )
            )
            await session.commit()

    def _ready_info(self, live: LiveSession) -> MediaInfo:
        state, message = self.delivery_state(live)
        if live.delivery != "hls":
            raise AppError("not_converting", "This session plays the file directly.", 409)
        if state == "preparing":
            raise AppError(
                "transcode_preparing",
                "Conversion is still getting ready.",
                409,
                {"Retry-After": "1"},
            )
        if state == "failed" or live.info is None:
            raise AppError("transcode_failed", message or "Conversion failed.", 422)
        return live.info

    def _ensure_transcoder(self, live: LiveSession) -> Transcoder:
        info = self._ready_info(live)
        if live.transcoder is not None and live.transcoder.generation == live.generation:
            return live.transcoder
        if live.gateway_url is None:
            live.gateway_key, live.gateway_url = self.gateway.register(
                GatewayTarget(
                    size=live.size,
                    content_type=live.format.content_type,
                    read=live.reader.read,
                    on_read=lambda position: self._gateway_read(live, position),
                    alive=lambda: not live.closing,
                )
            )
        if live.profile is None:
            live.profile = self.default_profile(live)
        if live.audio_stream is None:
            live.audio_stream = self.default_audio(live)
        assert info.duration is not None
        seconds = self.settings.transcode_segment_seconds
        text_streams = [i for i, s in enumerate(info.subtitles) if s.text_based]
        live.transcoder = Transcoder(
            ffmpeg=self.settings.ffmpeg_path,
            input_url=live.gateway_url,
            directory=self._hls_dir(live),
            profile=live.profile,
            generation=live.generation,
            segment_seconds=seconds,
            segment_count=segment_count(info.duration, seconds),
            audio_stream=live.audio_stream,
            subtitle_streams=text_streams[:MAX_SUBTITLE_STREAMS],
            preset=self.settings.transcode_preset,
            threads=self.settings.transcode_threads,
            nice=self.settings.transcode_nice,
            ahead_segments=max(self.settings.transcode_ahead_seconds // seconds, 2),
            max_cache_bytes=self.settings.transcode_max_cache_mib * 1024 * 1024,
            segment_timeout=self.settings.transcode_segment_timeout_seconds,
        )
        return live.transcoder

    async def _stop_transcoder(self, live: LiveSession) -> None:
        if live.transcoder is not None:
            await live.transcoder.stop()
            live.transcoder = None

    async def _gateway_read(self, live: LiveSession, position: int) -> None:
        """FFmpeg's reads are the playhead of a converted session."""
        live.touch()
        if live.window is not None:
            first_byte, _ = live.geometry.piece_file_span(live.window[0])
            _, last_byte = live.geometry.piece_file_span(live.window[1])
            if position < first_byte or position >= last_byte:
                await self.reposition(live, position)
                return
        live.playhead = min(max(position, 0), max(live.size - 1, 0))
        await self._apply_window(live)

    def master_playlist(self, live: LiveSession) -> str:
        info = self._ready_info(live)
        profile = live.profile or self.default_profile(live)
        width = info.video.width if info.video else None
        height = info.video.height if info.video else None
        return master_playlist(profile, width, height, live.generation, live.token)

    def media_playlist(self, live: LiveSession) -> str:
        info = self._ready_info(live)
        assert info.duration is not None
        return media_playlist(
            info.duration, self.settings.transcode_segment_seconds, live.generation, live.token
        )

    async def segment(self, live: LiveSession, name: str) -> Path:
        parsed = parse_segment_name(name)
        if parsed is None:
            raise NotFoundError("segment_not_found", "That segment does not exist.")
        generation, index = parsed
        if generation != live.generation:
            # A playlist from before a quality or audio change: tell the player to reload.
            raise AppError("segment_stale", "The conversion settings changed.", 410)
        transcoder = self._ensure_transcoder(live)
        live.touch()
        try:
            return await transcoder.segment(index)
        except TimeoutError as exc:
            raise AppError(
                "segment_timeout",
                "Conversion is waiting for the video to arrive.",
                503,
                {"Retry-After": "2"},
            ) from exc
        except TranscodeError as exc:
            raise AppError("transcode_failed", str(exc), 422) from exc

    def embedded_vtt(self, live: LiveSession, ordinal: int) -> str:
        """Cues from an embedded text subtitle, as far as conversion has reached."""
        info = live.info
        if info is None or not 0 <= ordinal < len(info.subtitles):
            raise NotFoundError("subtitle_not_found", "That subtitle track does not exist.")
        if not info.subtitles[ordinal].text_based:
            raise AppError("subtitle_unsupported", "Image-based subtitles can't be shown.", 422)
        if live.delivery != "hls" or live.transcoder is None:
            return merge_webvtt([])
        return merge_webvtt(live.transcoder.subtitle_texts(ordinal))

    async def next_episode(self, live: LiveSession) -> NextEpisode | None:
        """The following episode in metadata order, and a source that can play it.

        The current source comes first, so a season pack keeps playing from one torrent.
        """
        if live.episode_id is None:
            return None
        async with self.sessions() as session:
            item = await library.get_item(session, live.media_id)
            following = series.next_after(item, live.episode_id)
            if following is None:
                return None
            label, title, still = (
                series.episode_label(following),
                following.title,
                following.still_cache_key,
            )
            episode_id = following.id
        sources, _ = await self.sources.list_sources(page=1, page_size=100, media_id=live.media_id)
        ordered = sorted(sources, key=lambda source: source.id != live.source_id)
        for source in ordered:
            if source.availability_status != Availability.READY:
                continue
            if self.sources.effective_state(source) not in STARTABLE_STATES:
                continue
            file = next(
                (f for f in source.files if f.episode_id == episode_id and f.media_kind == "video"),
                None,
            )
            if file is not None:
                return NextEpisode(
                    episode_id, label, title, still, source.id, source.display_name,
                    file.torrent_file_index,
                )  # fmt: skip
        return NextEpisode(episode_id, label, title, still, None, None, None)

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
            # A viewer who chose a conversion quality keeps it; otherwise decide afresh.
            delivery="hls" if live.delivery == "hls" and live.profile else "auto",
            profile=live.profile.id if live.profile else None,
            replacing=live,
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
        if live.delivery == "hls":
            return  # FFmpeg's reads through the gateway move the window instead
        await self.reposition(live, int(seconds * live.byte_rate))

    async def report_progress(
        self, live: LiveSession, position: float, duration: float | None
    ) -> bool:
        if duration and duration > 0:
            # The browser knows the real duration, which beats any metadata estimate.
            live.duration_from_browser = True
            live.duration = duration
            live.byte_rate = max(live.size / duration, 1.0)
        if live.delivery == "direct":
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
        await self._stop_transcoder(live)
        if live.gateway_key:
            self.gateway.unregister(live.gateway_key)
        await asyncio.to_thread(shutil.rmtree, self._hls_dir(live), True)
        await live.reader.close()
        if live.active_streams:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(live.streams_idle.wait(), CLOSE_WAIT_SECONDS)
        resume = None
        # Deleting the data ends a background download too: its files are going away.
        downloading = await self.sources.release_playback(
            live.source_id, keep_download=not delete_data
        )
        if self.engine.is_active(live.source_id) and not downloading:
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
        if self.cache and not delete_data:
            # The finished session's data now counts against the limit like any other.
            manager = self.cache

            async def enforce() -> None:
                await manager.enforce()

            task = asyncio.create_task(enforce())
            self._probes.add(task)
            task.add_done_callback(self._probes.discard)
        log.info("playback_stopped", session_id=live.id, deleted_data=delete_data)

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                await self.sweep()
                self._sweeps += 1
                if self.cache and self._sweeps % CACHE_CHECK_SWEEPS == 0:
                    await self.cache.enforce()
            except Exception:
                log.exception("playback_sweep_failed")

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
                    direct_play_or_transcode=live.delivery,
                    transcode_profile=live.profile.id if live.profile else None,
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
