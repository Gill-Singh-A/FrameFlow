"""EZTV series search via its public JSON API."""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.providers.resilient import ResilientClient
from app.providers.torrent_search.base import TorrentSearchResult

log = get_logger(__name__)


class EztvProvider:
    provider_id = "eztv"
    display_name = "EZTV"

    def __init__(self, base_url: str, http: ResilientClient) -> None:
        self._base = base_url.rstrip("/")
        self._http = http

    async def search(
        self, query: str, *, category: str | None = None
    ) -> list[TorrentSearchResult]:
        if category == "movie":
            return []
        payload: Any = await self._http.get_json(
            f"{self._base}/api/get-torrents", params={"limit": "30", "page": "1", "imdb_id": "0"}
        )
        if not isinstance(payload, dict):
            return []
        torrents = payload.get("torrents")
        if not isinstance(torrents, list):
            return []
        lowered = query.lower()
        results: list[TorrentSearchResult] = []
        for item in torrents:
            if not isinstance(item, dict):
                continue
            name = str(item.get("title") or item.get("filename", ""))
            if not name or lowered not in name.lower():
                continue
            info_hash = str(item.get("hash", ""))
            if not info_hash:
                continue
            try:
                size = int(item.get("size_bytes") or item.get("size", 0))
                seeders = int(item.get("seeds", 0))
                leechers = int(item.get("peers", 0))
            except (ValueError, TypeError):
                continue
            results.append(
                TorrentSearchResult(
                    provider_id=self.provider_id,
                    name=name,
                    info_hash=info_hash.lower(),
                    size_bytes=size,
                    seeders=seeders,
                    leechers=leechers,
                    category="series",
                )
            )
        return results
