"""Allow-listed metadata providers, in preference order."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.providers.metadata.base import MetadataProvider
from app.providers.metadata.tmdb import TmdbProvider
from app.providers.metadata.tvmaze import TvmazeProvider
from app.providers.resilient import ResilientClient


class MetadataRegistry:
    def __init__(self, providers: list[MetadataProvider]) -> None:
        self.all = providers
        self._by_id = {p.provider_id: p for p in providers}

    def get(self, provider_id: str) -> MetadataProvider | None:
        return self._by_id.get(provider_id)

    @property
    def active(self) -> list[MetadataProvider]:
        return [p for p in self.all if p.configured]


def build_registry(settings: Settings, client: httpx.AsyncClient) -> MetadataRegistry:
    timeout = settings.metadata_timeout_seconds
    return MetadataRegistry(
        [
            TmdbProvider(
                settings,
                ResilientClient("tmdb", client, timeout_seconds=timeout, requests_per_second=20),
            ),
            # TVmaze documents a limit of 20 calls per 10 seconds.
            TvmazeProvider(
                settings,
                ResilientClient("tvmaze", client, timeout_seconds=timeout, requests_per_second=2),
            ),
        ]
    )
