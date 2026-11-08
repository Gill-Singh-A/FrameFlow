"""YTS movie search via its public JSON API."""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.providers.resilient import ResilientClient
from app.providers.torrent_search.base import TorrentSearchResult

log = get_logger(__name__)


class YtsProvider:
    provider_id = "yts"
    display_name = "YTS"

    def __init__(self, base_url: str, http: ResilientClient) -> None:
        self._base = base_url.rstrip("/")
        self._http = http

    async def search(
        self, query: str, *, category: str | None = None
    ) -> list[TorrentSearchResult]:
        if category == "series":
            return []
        payload: Any = await self._http.get_json(
            f"{self._base}/api/v2/list_movies.json",
            params={"query_term": query, "limit": "20", "sort_by": "seeds"},
        )
        if not isinstance(payload, dict):
            return []
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        movies = data.get("movies")
        if not isinstance(movies, list):
            return []
        results: list[TorrentSearchResult] = []
        for movie in movies:
            if not isinstance(movie, dict):
                continue
            title = str(movie.get("title_long") or movie.get("title", ""))
            torrents = movie.get("torrents")
            if not isinstance(torrents, list):
                continue
            for torrent in torrents:
                if not isinstance(torrent, dict):
                    continue
                info_hash = str(torrent.get("hash", ""))
                if not info_hash:
                    continue
                quality = str(torrent.get("quality", ""))
                try:
                    size = int(torrent.get("size_bytes", 0))
                    seeders = int(torrent.get("seeds", 0))
                    leechers = int(torrent.get("peers", 0))
                except (ValueError, TypeError):
                    continue
                name = f"{title} [{quality}]" if quality else title
                results.append(
                    TorrentSearchResult(
                        provider_id=self.provider_id,
                        name=name,
                        info_hash=info_hash.lower(),
                        size_bytes=size,
                        seeders=seeders,
                        leechers=leechers,
                        category="movie",
                    )
                )
        return results
