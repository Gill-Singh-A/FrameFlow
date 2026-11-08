"""Fetching urgent pieces from HTTP web seeds directly, for allow-listed catalogs.

libtorrent's own web-seed client has two problems for streaming, both seen against
Internet Archive: with large requests it ignores piece priorities and deadlines, and
it never completes a piece that spans a file boundary when the host redirects per
file. So for pieces playback is waiting on, FrameFlow fetches the bytes itself with
HTTP ranges, checks them against the torrent's SHA-1 piece hash, and hands them to
libtorrent, which checks them again.

This is only enabled for torrents from an allow-listed catalog, and every request and
redirect must stay on that catalog's hosts. A user-supplied torrent's web-seed URLs
are untrusted, so they never reach this code.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx

from app.core.logging import get_logger

log = get_logger(__name__)

MAX_REDIRECTS = 3
FETCH_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class FileSpan:
    path: str  # the torrent's own path, including the torrent name for multi-file
    offset: int  # within the file
    length: int


@dataclass(frozen=True, slots=True)
class PiecePlan:
    piece: int
    sha1: bytes
    spans: tuple[FileSpan, ...]
    seeds: tuple[str, ...]


def host_allowed(url: str, hosts: frozenset[str]) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme in {"http", "https"} and any(
        host == allowed or host.endswith(f".{allowed}") for allowed in hosts
    )


def seed_url(seed: str, path: str, single_file: bool) -> str:
    """BEP 19: a seed ending in "/" takes the file's path; otherwise it is the file."""
    if seed.endswith("/"):
        return seed + quote(path)
    return seed if single_file else f"{seed}/{quote(path)}"


class WebSeedFetcher:
    def __init__(self, client: httpx.AsyncClient, hosts: frozenset[str]) -> None:
        self.client = client
        self.hosts = hosts
        self.filled = 0
        self.rejected = 0

    async def _range(self, url: str, start: int, length: int) -> bytes | None:
        for _ in range(MAX_REDIRECTS + 1):
            if not host_allowed(url, self.hosts):
                return None
            response = await self.client.get(
                url,
                headers={"Range": f"bytes={start}-{start + length - 1}"},
                timeout=FETCH_TIMEOUT_SECONDS,
                follow_redirects=False,
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                url = response.headers.get("location", "")
                continue
            if response.status_code != 206 or len(response.content) != length:
                return None
            return response.content
        return None

    async def fetch(self, plan: PiecePlan, single_file: bool) -> bytes | None:
        """The piece's bytes, verified, or None if no allowed seed could supply them."""
        for seed in plan.seeds:
            if not host_allowed(seed, self.hosts):
                continue
            parts: list[bytes] = []
            try:
                for span in plan.spans:
                    chunk = await self._range(
                        seed_url(seed, span.path, single_file), span.offset, span.length
                    )
                    if chunk is None:
                        break
                    parts.append(chunk)
            except httpx.HTTPError:
                continue
            if len(parts) != len(plan.spans):
                continue
            data = b"".join(parts)
            if hashlib.sha1(data).digest() == plan.sha1:  # noqa: S324  (BitTorrent v1 hashes)
                self.filled += 1
                return data
            self.rejected += 1
            log.warning("web_seed_hash_mismatch", piece=plan.piece)
        return None


def plan_spans(
    piece: int, piece_length: int, total: int, files: Sequence[tuple[str, int, int]]
) -> tuple[FileSpan, ...]:
    """Splits a piece into per-file byte ranges. `files` is (path, offset, size)."""
    start = piece * piece_length
    end = min(start + piece_length, total)
    spans = []
    for path, offset, size in files:
        first, last = max(start, offset), min(end, offset + size)
        if first < last:
            spans.append(FileSpan(path, first - offset, last - first))
    return tuple(spans)
