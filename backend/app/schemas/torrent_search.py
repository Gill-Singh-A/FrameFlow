from __future__ import annotations

from pydantic import BaseModel, Field


class TorrentSearchResultOut(BaseModel):
    provider_id: str
    provider_name: str
    name: str
    info_hash: str
    magnet_uri: str
    size_bytes: int
    seeders: int
    leechers: int
    category: str | None


class TorrentSearchResponse(BaseModel):
    results: list[TorrentSearchResultOut]
    unavailable: list[str]


class TorrentSearchAddRequest(BaseModel):
    info_hash: str = Field(min_length=32, max_length=64)
    magnet_uri: str = Field(min_length=8, max_length=8192)
    media_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class AutoSearchRequest(BaseModel):
    quality: str | None = Field(default=None, max_length=20)
