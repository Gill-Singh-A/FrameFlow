"""Base types for torrent search providers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TorrentSearchResult:
    provider_id: str
    name: str
    info_hash: str
    size_bytes: int
    seeders: int
    leechers: int
    category: str | None

    @property
    def magnet_uri(self) -> str:
        trackers = [
            "udp://tracker.opentrackr.org:1337/announce",
            "udp://open.stealth.si:80/announce",
            "udp://tracker.openbittorrent.com:6969/announce",
            "udp://open.demonii.com:1337/announce",
            "udp://exodus.desync.com:6969/announce",
        ]
        tr = "&".join(f"tr={t}" for t in trackers)
        return f"magnet:?xt=urn:btih:{self.info_hash}&dn={self.name}&{tr}"


class TorrentSearchProvider(Protocol):
    provider_id: str
    display_name: str

    async def search(
        self, query: str, *, category: str | None = None
    ) -> list[TorrentSearchResult]: ...
