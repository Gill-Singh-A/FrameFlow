from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.enums import SessionStatus
from app.media.formats import Playability


class CreateSessionRequest(BaseModel):
    source_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    file_index: int = Field(ge=0, le=1_000_000)
    # Start here instead of the saved position, for example when switching sources.
    position_seconds: float | None = Field(default=None, ge=0, le=10**7)


class BufferInfo(BaseModel):
    buffered_bytes: int
    buffered_seconds: float
    startup_bytes: int
    startup_progress: float


class NetworkInfo(BaseModel):
    peers: int
    seeds: int
    download_rate: int
    upload_rate: int
    downloaded_bytes: int


class SessionOut(BaseModel):
    id: str
    token: str
    stream_url: str
    media_id: str
    episode_id: str | None
    source_id: str
    source_name: str
    file_name: str
    content_type: str
    playability: Playability
    status: SessionStatus
    message: str | None
    size_bytes: int
    duration_seconds: float | None
    resume_position_seconds: float | None
    buffer: BufferInfo
    network: NetworkInfo
    started_at: datetime


class SeekRequest(BaseModel):
    position_seconds: float = Field(ge=0, le=10**7)


class ProgressRequest(BaseModel):
    position_seconds: float = Field(ge=0, le=10**7)
    duration_seconds: float | None = Field(default=None, gt=0, le=10**7)


class ProgressResponse(BaseModel):
    is_watched: bool


class SwitchRequest(BaseModel):
    source_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    file_index: int = Field(ge=0, le=1_000_000)
    position_seconds: float = Field(ge=0, le=10**7)


class VideoTrack(BaseModel):
    codec: str
    width: int | None
    height: int | None
    frame_rate: float | None


class AudioTrack(BaseModel):
    index: int
    codec: str
    language: str | None
    title: str | None
    channels: int | None
    default: bool


class SubtitleTrack(BaseModel):
    id: str
    kind: Literal["external", "embedded"]
    language: str | None
    label: str
    available: bool
    url: str | None
    reason: str | None


class TracksOut(BaseModel):
    """What the file contains. Audio switching and embedded subtitles need Phase 5."""

    probe: Literal["pending", "running", "ready", "failed"]
    duration_seconds: float | None
    container: str | None
    video: VideoTrack | None
    audio: list[AudioTrack]
    audio_switching: Literal["single", "needs_transcode"]
    subtitles: list[SubtitleTrack]
