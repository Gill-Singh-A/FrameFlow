"""The Pirate Bay search via apibay.org JSON API."""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.providers.resilient import ResilientClient
from app.providers.torrent_search.base import TorrentSearchResult

log = get_logger(__name__)

# TPB category codes for video
_VIDEO_CATEGORY = "200"
_HD_MOVIES = "207"
_HD_TV = "208"

_CATEGORY_MAP: dict[str, str] = {
    "movie": "201,207",
    "series": "205,208",
}


class PirateBayProvider:
    provider_id = "piratebay"
    display_name = "The Pirate Bay"

    def __init__(self, base_url: str, http: ResilientClient) -> None:
        self._base = base_url.rstrip("/")
        self._http = http

    async def search(
        self, query: str, *, category: str | None = None
    ) -> list[TorrentSearchResult]:
        cat = _CATEGORY_MAP.get(category or "", _VIDEO_CATEGORY)
        payload: Any = await self._http.get_json(
            f"{self._base}/q.php", params={"q": query, "cat": cat}
        )
        if not isinstance(payload, list):
            return []
        results: list[TorrentSearchResult] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            info_hash = str(item.get("info_hash", ""))
            name = str(item.get("name", ""))
            if not info_hash or info_hash == "0" or not name or name == "No results returned":
                continue
            try:
                size = int(item.get("size", 0))
                seeders = int(item.get("seeders", 0))
                leechers = int(item.get("leechers", 0))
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
                    category=str(item.get("category", "")),
                )
            )
        return results
