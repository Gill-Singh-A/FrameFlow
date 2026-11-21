"""1337x search by reading its search pages; it publishes no API.

A search page carries names, sizes and peer counts but not info hashes: each hash
lives on that result's own page. So a search here costs one request for the list
plus one per result followed, which is why `detail_limit` bounds how many of the
best-seeded rows are followed rather than following all of them.
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import quote

from app.core.logging import get_logger
from app.providers.resilient import ProviderError, ResilientClient
from app.providers.torrent_search.base import TorrentSearchResult
from app.providers.torrent_search.scrape import (
    ResultRow,
    find_info_hash,
    parse_size,
    read_result_rows,
)

log = get_logger(__name__)

_LINK_PREFIX = "/torrent/"
# A result's own page, as the site writes it: /torrent/<id>/<slug>/
_DETAIL_PATH_RE = re.compile(r"^/torrent/[0-9]{1,12}/[^/]{0,200}/?$")

_CATEGORY_SECTIONS = {"movie": "Movies", "series": "TV"}


def _search_term(query: str) -> str:
    """A query as one path segment, with nothing left that could change the path.

    The query reaches 1337x inside a URL path rather than a parameter, so every
    reserved character is encoded, and dots along with them: `quote` leaves those
    alone, and a bare `..` would walk the request to a different endpoint.
    """
    return quote(query, safe="").replace(".", "%2E")


class X1337Provider:
    provider_id = "1337x"
    display_name = "1337x"

    def __init__(self, base_url: str, http: ResilientClient, *, detail_limit: int) -> None:
        self._base = base_url.rstrip("/")
        self._http = http
        self._detail_limit = detail_limit

    async def search(self, query: str, *, category: str | None = None) -> list[TorrentSearchResult]:
        rows = read_result_rows(await self._http.get_text(self._url(query, category)), _LINK_PREFIX)
        rows = [row for row in rows if _DETAIL_PATH_RE.match(row.path)]
        rows.sort(key=lambda row: row.seeders, reverse=True)
        followed = rows[: self._detail_limit]

        hashes = await asyncio.gather(*[self._info_hash(row) for row in followed])
        if followed and all(info_hash is None for info_hash in hashes):
            # Every result page refused or went unread. Reporting "no results"
            # would say the indexer has nothing, which is a different thing.
            raise ProviderError(
                self.provider_id,
                "unavailable",
                "1337x listed results but would not serve their details.",
            )

        results = [
            _as_result(self.provider_id, row, info_hash, category)
            for row, info_hash in zip(followed, hashes, strict=True)
            if info_hash is not None
        ]
        return [result for result in results if result is not None]

    def _url(self, query: str, category: str | None) -> str:
        section = _CATEGORY_SECTIONS.get(category or "")
        term = _search_term(query)
        if section is not None:
            return f"{self._base}/category-search/{term}/{section}/1/"
        return f"{self._base}/search/{term}/1/"

    async def _info_hash(self, row: ResultRow) -> str | None:
        """The hash from a result's own page, or None if that page cannot be read.

        One unreadable page costs one result, not the whole search, so the error
        is swallowed here; `search` decides what it means that none came back.
        """
        try:
            markup = await self._http.get_text(f"{self._base}{row.path}")
        except ProviderError as error:
            log.debug("torrent_detail_unread", provider="1337x", kind=error.kind)
            return None
        return find_info_hash(markup)


def _as_result(
    provider_id: str, row: ResultRow, info_hash: str, category: str | None
) -> TorrentSearchResult | None:
    size = parse_size(row.size_text)
    if size is None:
        return None
    return TorrentSearchResult(
        provider_id=provider_id,
        name=row.name,
        info_hash=info_hash,
        size_bytes=size,
        seeders=row.seeders,
        leechers=row.leechers,
        category=category,
    )
