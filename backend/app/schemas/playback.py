from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.enums import SessionStatus
from app.media.formats import Playability

ProfileId = Literal["1080p", "720p", "480p"]


class CreateSessionRequest(BaseModel):
    source_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    file_index: int = Field(ge=0, le=1_000_000)
    # Start here instead of the saved position, for example when switching sources.
    position_seconds: float | None = Field(default=None, ge=0, le=10**7)
    # "auto" plays the file directly unless no browser can open its container.
    delivery: Literal["auto", "direct", "hls"] = "auto"
    profile: ProfileId | None = None


class DeliveryRequest(BaseModel):
    mode: Literal["direct", "hls"]
    profile: ProfileId | None = None
    audio_stream: int | None = Field(default=None, ge=0, le=64)


class DeliveryOut(BaseModel):
    """How the video reaches the browser. `playlist_url` is set once HLS is ready."""

    mode: Literal["direct", "hls"]
    state: Literal["direct", "preparing", "ready", "failed"]
    message: str | None
    profile: ProfileId | None
    audio_stream: int | None
    generation: int
    playlist_url: str | None
    converting: Literal["idle", "running", "paused", "finished", "failed"] | None
    converted_until_seconds: float | None


class BufferInfo(BaseModel):
    buffered_bytes: int
    buffered_seconds: float
    startup_bytes: int
    startup_progress: float
    # Parts of the file on disk, as `[start, end]` fractions of it. Several, because
    # the file arrives in priority tiers: the start, the window around the playhead,
    # and any container index at the end.
    downloaded_spans: list[tuple[float, float]] = []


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
    media_title: str
    content_type: str
    playability: Playability
    status: SessionStatus
    message: str | None
    size_bytes: int
    duration_seconds: float | None
    resume_position_seconds: float | None
    buffer: BufferInfo
    network: NetworkInfo
    delivery: DeliveryOut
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
    # Embedded subtitles are extracted by conversion, so selecting one switches to it.
    requires_conversion: bool
    url: str | None
    reason: str | None


class DirectPlayOut(BaseModel):
    """`mime` is for the browser's canPlayType; None means no browser can play it."""

    mime: str | None
    reason: str | None


class QualityOut(BaseModel):
    id: ProfileId
    label: str
    height: int


class TracksOut(BaseModel):
    """What the file contains, and what playing it directly would need."""

    probe: Literal["pending", "running", "ready", "failed"]
    duration_seconds: float | None
    container: str | None
    video: VideoTrack | None
    audio: list[AudioTrack]
    # Browsers play one audio track; choosing another one means converting.
    audio_switching: Literal["single", "conversion", "unavailable"]
    subtitles: list[SubtitleTrack]
    direct_play: DirectPlayOut | None
    conversion_available: bool
    qualities: list[QualityOut]


class NextEpisodeOut(BaseModel):
    episode_id: str
    label: str
    title: str | None
    still_url: str | None
    # False when no ready, authorized source has a file for this episode.
    available: bool
    source_id: str | None
    source_name: str | None
    file_index: int | None
