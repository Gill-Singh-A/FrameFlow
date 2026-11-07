from __future__ import annotations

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
    max_sessions: int


class SettingsResponse(BaseModel):
    featured_enabled: bool
    next_episode_countdown_seconds: int
    metadata_providers: list[ProviderInfo]
    torrent_engine: TorrentEngineInfo
    conversion: ConversionInfo


class SettingsPatch(BaseModel):
    featured_enabled: bool | None = None
    next_episode_countdown_seconds: int | None = Field(default=None, ge=0, le=60)
