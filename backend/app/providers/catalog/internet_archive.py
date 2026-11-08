"""Internet Archive adapter, limited to items that declare an open license.

An item qualifies only through its own `licenseurl` metadata: a Creative Commons
license or a public-domain mark. Items without one are excluded even when they look
old, because FrameFlow does not guess at rights.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.logging import get_logger
from app.providers.catalog.base import CatalogQuery, CatalogSourceCandidate
from app.providers.metadata.normalize import clean_text
from app.providers.resilient import ProviderError, ResilientClient

log = get_logger(__name__)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_QUERY_WORD = re.compile(r"[^\w\s]", re.UNICODE)
_OPEN_LICENSE = re.compile(
    r"^https?://creativecommons\.org/(publicdomain/(mark|zero)/|licenses/[a-z-]+/)[\d.]+",
    re.I,
)
_YEAR = re.compile(r"^\d{4}")
FIELDS = ("identifier", "title", "year", "date", "description", "licenseurl")
MAX_REDIRECTS = 3
FETCH_ATTEMPTS = 3
FETCH_TIMEOUT_SECONDS = 20.0


class _RetryableFetchError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(str(status))
        self.status = status


def rights_statement(url: str) -> str:
    lowered = url.lower()
    if "/publicdomain/mark/" in lowered:
        return "Public Domain Mark"
    if "/publicdomain/zero/" in lowered:
        return "CC0 public-domain dedication"
    match = re.search(r"/licenses/([a-z-]+)/([\d.]+)", lowered)
    return f"CC {match[1].upper()} {match[2]}" if match else "Open license"


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


class InternetArchiveProvider:
    provider_id = "internet_archive"
    display_name = "Internet Archive"
    source_policy = "Only items that declare a Creative Commons license or public-domain mark."
    web_seed_hosts = frozenset({"archive.org"})

    def __init__(
        self,
        base_url: str,
        http: ResilientClient,
        client: httpx.AsyncClient,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._http = http
        self._client = client
        self._sleep = sleep

    def _candidate(self, row: Any) -> CatalogSourceCandidate | None:
        if not isinstance(row, dict):
            return None
        identifier = _first(row.get("identifier"))
        license_url = _first(row.get("licenseurl"))
        title = clean_text(_first(row.get("title")))
        if (
            not isinstance(identifier, str)
            or not _IDENTIFIER.match(identifier)
            or not isinstance(license_url, str)
            or not _OPEN_LICENSE.match(license_url)
            or not title
        ):
            return None
        year_text = str(_first(row.get("year")) or _first(row.get("date")) or "")
        year = _YEAR.match(year_text)
        return CatalogSourceCandidate(
            provider_id=self.provider_id,
            source_id=identifier,
            title=title[:300],
            year=int(year[0]) if year else None,
            description=clean_text(_first(row.get("description"))),
            rights_statement=rights_statement(license_url),
            rights_url=license_url,
        )

    async def search(self, query: CatalogQuery) -> list[CatalogSourceCandidate]:
        words = _QUERY_WORD.sub(" ", query.text).split()
        if not words:
            return []
        clause = " AND ".join(f"title:({word})" for word in words[:8])
        filter_clause = "mediatype:movies AND (licenseurl:*publicdomain* OR licenseurl:*licenses*)"
        params: list[tuple[str, str]] = [
            ("q", f"{clause} AND {filter_clause}"),
            ("rows", str(query.limit)),
            ("output", "json"),
            *(("fl[]", field) for field in FIELDS),
        ]
        payload = await self._http.get_json(f"{self._base}/advancedsearch.php", params=params)
        response = payload.get("response") if isinstance(payload, dict) else None
        rows = response.get("docs") if isinstance(response, dict) else None
        if not isinstance(rows, list):
            return []
        return [c for row in rows if (c := self._candidate(row))]

    async def get_source(self, source_id: str) -> CatalogSourceCandidate | None:
        if not _IDENTIFIER.match(source_id):
            return None
        payload = await self._http.get_json(f"{self._base}/metadata/{source_id}")
        block = payload.get("metadata") if isinstance(payload, dict) else None
        return self._candidate(block)

    async def fetch_torrent(self, source_id: str, max_bytes: int) -> bytes:
        if not _IDENTIFIER.match(source_id):
            raise ProviderError(self.provider_id, "bad_request", "That item ID is not valid.")
        last_error = ProviderError(
            self.provider_id, "unavailable", "The catalog could not be reached."
        )
        # Each attempt re-enters at archive.org, which can pick a healthier storage node.
        for attempt in range(FETCH_ATTEMPTS):
            if attempt:
                await self._sleep(0.5 * attempt)
            try:
                return await self._fetch_once(source_id, max_bytes)
            except _RetryableFetchError as exc:
                log.info("catalog_fetch_retry", provider=self.provider_id, status=exc.status)
            except httpx.HTTPError:
                log.info("catalog_fetch_retry", provider=self.provider_id, status=None)
        raise last_error

    async def _fetch_once(self, source_id: str, max_bytes: int) -> bytes:
        url = f"{self._base}/download/{source_id}/{source_id}_archive.torrent"
        origin = urlsplit(self._base).hostname or ""
        for _ in range(MAX_REDIRECTS + 1):
            async with self._client.stream(
                "GET", url, timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    url = self._checked_redirect(response.headers.get("location"), origin)
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    raise _RetryableFetchError(response.status_code)
                if response.status_code != 200:
                    raise ProviderError(
                        self.provider_id, "unavailable", "The item has no torrent available."
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ProviderError(
                            self.provider_id, "too_large", "The item's torrent is too large."
                        )
                return bytes(body)
        raise ProviderError(self.provider_id, "unavailable", "The catalog redirected too often.")

    def _checked_redirect(self, location: str | None, origin: str) -> str:
        """Redirects may only stay on the catalog's own storage hosts."""
        parts = urlsplit(location or "")
        host = parts.hostname or ""
        if parts.scheme == urlsplit(self._base).scheme and (
            host == origin or host.endswith(f".{origin}")
        ):
            return location or ""
        raise ProviderError(self.provider_id, "unavailable", "The catalog redirected elsewhere.")
