from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class Live(BaseModel):
    status: Literal["ok"] = "ok"


class Check(BaseModel):
    name: str
    status: Literal["ok", "degraded", "failed"]
    detail: str | None = None


class Ready(BaseModel):
    status: Literal["ok", "degraded", "failed"]
    version: str
    checks: list[Check]


class ProviderInfo(BaseModel):
    id: str
    display_name: str
    configured: bool
    attribution: str
    media_types: list[str]


class TorrentEngineInfo(BaseModel):
    version: str
    running: bool
    listening: bool
    listen_port: int | None
    active_torrents: int
    max_active_sessions: int
    dht_enabled: bool
    pex_enabled: bool


class ConversionInfo(BaseModel):
    enabled: bool
    ffmpeg_found: bool
    default_profile: str
    max_profile: str
    max_sessions: int


class TorrentSearchInfo(BaseModel):
    any_enabled: bool
    auto_source_enabled: bool


class SettingsResponse(BaseModel):
    featured_enabled: bool
    next_episode_countdown_seconds: int
    metadata_providers: list[ProviderInfo]
    torrent_engine: TorrentEngineInfo
    conversion: ConversionInfo
    torrent_search: TorrentSearchInfo


class SettingsPatch(BaseModel):
    featured_enabled: bool | None = None
    next_episode_countdown_seconds: int | None = Field(default=None, ge=0, le=60)
    auto_source_enabled: bool | None = None


class SourceCacheOut(BaseModel):
    source_id: str
    name: str | None  # None when the source was removed and its data kept
    title: str | None
    bytes: int
    active: bool
    last_used: datetime


class CacheOut(BaseModel):
    """Disk use. Only downloaded media counts against `limit_bytes`."""

    media_bytes: int
    conversion_bytes: int
    artwork_bytes: int
    backup_bytes: int
    limit_bytes: int
    # The limit from PLAYBACK_MAX_CACHE_GIB, and whether Settings overrides it.
    default_limit_bytes: int
    limit_is_default: bool
    sources: list[SourceCacheOut]


class CacheLimitRequest(BaseModel):
    """A new cache limit in GiB, or null to go back to PLAYBACK_MAX_CACHE_GIB."""

    limit_gib: float | None = Field(default=None, ge=1, le=100_000)


class ClearCacheRequest(BaseModel):
    source_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class ClearCacheResponse(BaseModel):
    freed_bytes: int
    skipped_in_use: int


class BackupOut(BaseModel):
    name: str
    size_bytes: int
    created_at: datetime
    app_version: str | None
    schema_revision: str | None
    includes: list[str]


class CreateBackupRequest(BaseModel):
    include_artwork: bool = False


class DeviceOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    last_seen_at: datetime | None
    last_address: str | None
    current: bool


class AuthStatus(BaseModel):
    """`trusted` is what the UI needs: false means show the pairing screen."""

    lan_enabled: bool
    trusted: bool
    local: bool
    device: DeviceOut | None


class PairRequest(BaseModel):
    code: str = Field(min_length=8, max_length=16)
    name: str = Field(min_length=1, max_length=80)


class PairingCodeOut(BaseModel):
    code: str
    expires_at: datetime
