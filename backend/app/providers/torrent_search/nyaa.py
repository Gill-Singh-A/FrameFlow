"""Nyaa search via its public RSS feed."""

from __future__ import annotations

import re

from app.core.logging import get_logger
from app.providers.resilient import ResilientClient
from app.providers.torrent_search.base import TorrentSearchResult
from app.providers.torrent_search.scrape import parse_count, parse_size, read_feed_items

log = get_logger(__name__)

# `html.parser` lowercases tag names, so `<nyaa:infoHash>` is read as `nyaa:infohash`.
_FIELDS = frozenset(
    {
        "title",
        "nyaa:infohash",
        "nyaa:seeders",
        "nyaa:leechers",
        "nyaa:size",
        "nyaa:categoryid",
        "nyaa:category",
    }
)

# Nyaa indexes more than video. A category id is "<top>_<sub>", and only these two
# top-level ids hold anything FrameFlow can play; the rest are audio, literature,
# pictures, and software.
_VIDEO_CATEGORIES = ("1_", "4_")  # 1 = Anime, 4 = Live Action

_INFO_HASH_RE = re.compile(r"^[0-9a-f]{40}$")


class NyaaProvider:
    provider_id = "nyaa"
    display_name = "Nyaa"

    def __init__(self, base_url: str, http: ResilientClient) -> None:
        self._base = base_url.rstrip("/")
        self._http = http

    async def search(self, query: str, *, category: str | None = None) -> list[TorrentSearchResult]:
        """Every video result Nyaa's feed returns for `query`.

        `category` is not forwarded. Nyaa files an anime film and an anime series
        under the same categories, so narrowing to "movie" or "series" would drop
        correct results without excluding any wrong ones. Non-video categories are
        dropped here instead, and each result reports the category Nyaa gave it.
        """
        markup = await self._http.get_text(
            f"{self._base}/",
            params={"page": "rss", "q": query, "c": "0_0", "f": "0"},
        )
        results: list[TorrentSearchResult] = []
        for item in read_feed_items(markup, "item", _FIELDS):
            result = _as_result(self.provider_id, item)
            if result is not None:
                results.append(result)
        return results


def _as_result(provider_id: str, item: dict[str, str]) -> TorrentSearchResult | None:
    """One feed item as a result, or None when it is not a usable video torrent."""
    category_id = item.get("nyaa:categoryid", "")
    if not category_id.startswith(_VIDEO_CATEGORIES):
        return None

    name = item.get("title", "").strip()
    info_hash = item.get("nyaa:infohash", "").strip().lower()
    # The hash goes straight into a magnet link, so it is checked, not trusted.
    if not name or not _INFO_HASH_RE.match(info_hash):
        return None

    size = parse_size(item.get("nyaa:size"))
    seeders = parse_count(item.get("nyaa:seeders"))
    leechers = parse_count(item.get("nyaa:leechers"))
    if size is None or seeders is None or leechers is None:
        return None

    return TorrentSearchResult(
        provider_id=provider_id,
        name=name,
        info_hash=info_hash,
        size_bytes=size,
        seeders=seeders,
        leechers=leechers,
        category=item.get("nyaa:category") or None,
    )
