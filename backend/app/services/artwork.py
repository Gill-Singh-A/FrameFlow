"""On-disk artwork cache.

An artwork reference is `<provider>/<provider-specific ref>`. Only a provider's own
`image_url` can turn a reference into a URL, so clients can never make the server
fetch an arbitrary address. Files are named by a hash and checked by magic bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.domain.enums import JobKind
from app.providers.metadata.registry import MetadataRegistry
from app.services.jobs import JobRunner

log = get_logger(__name__)

MAX_ARTWORK_BYTES = 10 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 10.0
PREFETCH_CONCURRENCY = 4


def sniff_image_type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True, slots=True)
class CachedArtwork:
    path: Path
    content_type: str


class ArtworkService:
    def __init__(
        self, directory: Path, registry: MetadataRegistry, client: httpx.AsyncClient
    ) -> None:
        self.directory = directory
        self.registry = registry
        self.client = client

    def _path(self, ref: str) -> Path:
        digest = hashlib.sha256(ref.encode()).hexdigest()
        return self.directory / digest[:2] / digest

    def _resolve_url(self, ref: str) -> str | None:
        provider_id, _, provider_ref = ref.partition("/")
        provider = self.registry.get(provider_id)
        return provider.image_url(provider_ref) if provider else None

    def _read_cached(self, ref: str) -> CachedArtwork | None:
        path = self._path(ref)
        try:
            with path.open("rb") as handle:
                content_type = sniff_image_type(handle.read(16))
        except OSError:
            return None
        return CachedArtwork(path, content_type) if content_type else None

    async def get(self, ref: str) -> CachedArtwork:
        url = self._resolve_url(ref)
        if url is None:
            raise NotFoundError("artwork_unavailable", "This artwork is not available.")
        cached = await asyncio.to_thread(self._read_cached, ref)
        if cached:
            return cached
        fetched = await self._fetch(ref, url)
        if fetched is None:
            raise NotFoundError("artwork_unavailable", "This artwork is not available.")
        return fetched

    async def _fetch(self, ref: str, url: str) -> CachedArtwork | None:
        target = self._path(ref)
        temp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.part")
        try:
            async with self.client.stream(
                "GET", url, timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False
            ) as response:
                if response.status_code != 200:
                    return None
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_ARTWORK_BYTES:
                        return None
        except httpx.HTTPError:
            log.info("artwork_fetch_failed", provider=ref.partition("/")[0])
            return None

        content_type = sniff_image_type(bytes(body[:16]))
        if content_type is None:
            return None

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(body)
            os.replace(temp, target)

        await asyncio.to_thread(write)
        return CachedArtwork(target, content_type)

    async def prefetch(self, refs: Iterable[str]) -> tuple[int, int]:
        """Caches references for offline use. Returns (succeeded, attempted)."""
        unique = list(dict.fromkeys(refs))
        gate = asyncio.Semaphore(PREFETCH_CONCURRENCY)

        async def one(ref: str) -> bool:
            async with gate:
                try:
                    await self.get(ref)
                except NotFoundError:
                    return False
                return True

        outcomes = await asyncio.gather(*(one(r) for r in unique))
        return sum(outcomes), len(unique)


async def schedule_artwork(
    jobs: JobRunner, artwork: ArtworkService, media_id: str, refs: list[str]
) -> None:
    async def work() -> str | None:
        done, attempted = await artwork.prefetch(refs)
        return f"{attempted - done} of {attempted} images unavailable" if done < attempted else None

    if refs:
        await jobs.submit(JobKind.ARTWORK_CACHE, media_id, work)


def scoped_ref(provider: str, ref: str | None) -> str | None:
    return f"{provider}/{ref}" if ref else None


def artwork_url(cache_key: str | None) -> str | None:
    return f"/api/v1/artwork/{cache_key}" if cache_key else None
