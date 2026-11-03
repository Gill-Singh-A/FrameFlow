"""The allow-list of catalog adapters.

Adding an entry here is a reviewed decision. Do not add unlicensed torrent indexes.
"""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.providers.catalog.base import AuthorizedCatalogProvider
from app.providers.catalog.internet_archive import InternetArchiveProvider
from app.providers.resilient import ResilientClient


class CatalogRegistry:
    def __init__(
        self,
        providers: list[AuthorizedCatalogProvider],
        known: dict[str, str],
    ) -> None:
        self.enabled = providers
        self.known = known  # every reviewed provider, enabled or not: id -> name
        self._by_id = {p.provider_id: p for p in providers}

    def get(self, provider_id: str) -> AuthorizedCatalogProvider | None:
        return self._by_id.get(provider_id)


def build_catalog_registry(settings: Settings, client: httpx.AsyncClient) -> CatalogRegistry:
    providers: list[AuthorizedCatalogProvider] = []
    if settings.catalog_internet_archive_enabled:
        http = ResilientClient(
            InternetArchiveProvider.provider_id,
            client,
            timeout_seconds=settings.metadata_timeout_seconds * 2,
            requests_per_second=1,
        )
        providers.append(InternetArchiveProvider(settings.internet_archive_base_url, http, client))
    return CatalogRegistry(
        providers,
        {InternetArchiveProvider.provider_id: InternetArchiveProvider.display_name},
    )
