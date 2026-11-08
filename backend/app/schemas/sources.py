from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.sources import AuthorizationState, Availability, SourceKind
from app.media.formats import Playability


class SourceFileOut(BaseModel):
    index: int
    path: str
    size_bytes: int
    media_kind: Literal["video", "subtitle"]
    season: int | None
    episode: int | None
    episode_id: str | None
    is_selected: bool
    content_type: str
    playability: Playability


class SourceHealth(BaseModel):
    """What the last real playback of this source saw. It is not a prediction."""

    active: bool
    downloading: bool
    download_progress: float | None
    last_status: str | None
    last_played_at: datetime | None
    download_rate: int | None
    peers: int | None
    message: str | None


class SourceOut(BaseModel):
    """Everything known about a source. Tracker URLs and local paths are never included."""

    id: str
    media_id: str | None
    media_title: str | None
    provider_id: str
    provider_name: str
    kind: SourceKind
    display_name: str
    info_hash: str
    authorization_state: AuthorizationState
    rights_confirmation_at: datetime | None
    rights_statement: str | None
    rights_url: str | None
    availability_status: Availability
    status_message: str | None
    last_checked_at: datetime | None
    total_size_bytes: int | None
    file_count: int | None
    hidden_file_count: int
    metadata_match_confidence: float | None
    health: SourceHealth
    files: list[SourceFileOut]
    created_at: datetime


class ImportResponse(BaseModel):
    id: str
    created: bool


class MagnetImportRequest(BaseModel):
    magnet_uri: str = Field(min_length=8, max_length=8192)
    rights_confirmed: bool = False
    media_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class CatalogImportRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=32)
    source_id: str = Field(min_length=1, max_length=128)
    media_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class SelectFilesRequest(BaseModel):
    file_indices: list[int] = Field(max_length=10_000)


class AttachRequest(BaseModel):
    media_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    provider: str | None = Field(default=None, max_length=32)
    external_id: str | None = Field(default=None, max_length=64)


class CatalogProviderOut(BaseModel):
    id: str
    display_name: str
    enabled: bool
    source_policy: str | None


class CatalogResult(BaseModel):
    provider_id: str
    provider_name: str
    source_id: str
    title: str
    year: int | None
    description: str | None
    rights_statement: str
    rights_url: str | None


class CatalogSearchResponse(BaseModel):
    results: list[CatalogResult]
    unavailable: list[str]
