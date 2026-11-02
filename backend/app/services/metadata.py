"""Metadata search and enrichment across providers.

Nothing here can start a download: results describe titles, and adding one to the
library stores a description, without any associated source.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError, NotFoundError
from app.db.models import MetadataCacheEntry
from app.domain.enums import MediaType
from app.domain.matching import MatchQuery, normalize_title, score_match
from app.providers.metadata.base import Candidate, Details, MetadataProvider
from app.providers.metadata.registry import MetadataRegistry
from app.providers.resilient import ProviderError, ProviderNotFoundError

_EXTERNAL_LOOKUP = re.compile(r"^(?P<provider>[a-z]+):(?P<external>[a-z0-9/]{1,32})$")


@dataclass(frozen=True, slots=True)
class ProviderOutcome:
    provider: str
    status: str  # ok | cached | unavailable
    message: str | None = None


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    candidates: list[Candidate]
    providers: list[ProviderOutcome]


@dataclass(frozen=True, slots=True)
class CandidateFilters:
    media_type: str | None = None
    genre: str | None = None
    year: int | None = None
    language: str | None = None

    def accepts(self, c: Candidate) -> bool:
        if self.media_type == "documentary":
            type_ok = c.is_documentary
        else:
            type_ok = self.media_type is None or c.media_type == self.media_type
        return (
            type_ok
            and (self.genre is None or self.genre in c.genres)
            and (self.year is None or c.year == self.year)
            and (self.language is None or c.language == self.language)
        )


def _to_payload(candidate: Candidate) -> dict[str, Any]:
    return asdict(candidate)


def _from_payload(row: dict[str, Any]) -> Candidate:
    return Candidate(
        **{**row, "media_type": MediaType(row["media_type"]), "genres": tuple(row["genres"])}
    )


class MetadataService:
    def __init__(
        self,
        registry: MetadataRegistry,
        sessions: async_sessionmaker[AsyncSession],
        *,
        search_cache_hours: int,
        deadline_seconds: float,
    ) -> None:
        self.registry = registry
        self.sessions = sessions
        self.cache_ttl = timedelta(hours=search_cache_hours)
        self.deadline = deadline_seconds

    async def search(self, query: str) -> SearchOutcome:
        lookup = await self._external_lookup(query)
        if lookup is not None:
            return lookup

        providers = self.registry.active
        outcomes = await asyncio.gather(*(self._search_one(p, query) for p in providers))
        statuses = [status for _, status in outcomes]
        merged: list[Candidate] = []
        seen: set[tuple[str, int | None]] = set()
        for candidates, _ in outcomes:  # registry order decides who wins a duplicate
            for candidate in candidates:
                identity = (normalize_title(candidate.title), candidate.year)
                if identity not in seen:
                    seen.add(identity)
                    merged.append(candidate)
        return SearchOutcome(merged, statuses)

    async def _external_lookup(self, query: str) -> SearchOutcome | None:
        """Handles `tmdb:movie/603` and `tvmaze:82`-style queries."""
        match = _EXTERNAL_LOOKUP.match(query.strip().lower())
        if match is None:
            return None
        provider = self.registry.get(match["provider"])
        if provider is None or not provider.is_valid_external_id(match["external"]):
            return None
        if not provider.configured:
            return SearchOutcome(
                [], [ProviderOutcome(provider.provider_id, "unavailable", "Not configured.")]
            )
        try:
            details = await provider.get_details(match["external"])
        except ProviderNotFoundError:
            return SearchOutcome([], [ProviderOutcome(provider.provider_id, "ok")])
        except ProviderError as exc:
            return SearchOutcome(
                [], [ProviderOutcome(provider.provider_id, "unavailable", exc.message)]
            )
        candidate = Candidate(
            provider=details.provider,
            external_id=details.external_id,
            media_type=details.media_type,
            is_documentary=details.is_documentary,
            title=details.title,
            original_title=details.original_title,
            overview=details.overview,
            year=details.year,
            language=details.languages[0] if details.languages else None,
            genres=details.genres,
            poster_ref=details.poster_ref,
            backdrop_ref=details.backdrop_ref,
        )
        return SearchOutcome([candidate], [ProviderOutcome(provider.provider_id, "ok")])

    async def _search_one(
        self, provider: MetadataProvider, query: str
    ) -> tuple[list[Candidate], ProviderOutcome]:
        key = self._cache_key(provider.provider_id, query)
        entry = await self._cache_get(key)
        now = datetime.now(UTC)
        if entry and now - entry.fetched_at.replace(tzinfo=UTC) < self.cache_ttl:
            return self._cached(entry), ProviderOutcome(provider.provider_id, "ok")

        try:
            async with asyncio.timeout(self.deadline):
                candidates = await provider.search(query)
        except (ProviderError, TimeoutError) as exc:
            message = (
                exc.message if isinstance(exc, ProviderError) else "The provider took too long."
            )
            if entry:
                return self._cached(entry), ProviderOutcome(
                    provider.provider_id, "cached", f"{message} Showing saved results."
                )
            return [], ProviderOutcome(provider.provider_id, "unavailable", message)

        await self._cache_put(key, provider.provider_id, candidates)
        return candidates, ProviderOutcome(provider.provider_id, "ok")

    @staticmethod
    def _cached(entry: MetadataCacheEntry) -> list[Candidate]:
        return [_from_payload(row) for row in entry.payload_json]

    @staticmethod
    def _cache_key(provider_id: str, query: str) -> str:
        return hashlib.sha256(f"search\0{provider_id}\0{query.casefold()}".encode()).hexdigest()

    async def _cache_get(self, key: str) -> MetadataCacheEntry | None:
        async with self.sessions() as session:
            return await session.get(MetadataCacheEntry, key)

    async def _cache_put(self, key: str, provider_id: str, candidates: list[Candidate]) -> None:
        async with self.sessions() as session:
            await session.merge(
                MetadataCacheEntry(
                    cache_key=key,
                    provider=provider_id,
                    payload_json=[_to_payload(c) for c in candidates],
                    fetched_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def details(self, provider_id: str, external_id: str) -> Details:
        provider = self.registry.get(provider_id)
        if provider is None or not provider.is_valid_external_id(external_id):
            raise NotFoundError("metadata_not_found", "That metadata entry does not exist.")
        if not provider.configured:
            raise AppError(
                "provider_not_configured",
                f"{provider.display_name} is not configured on this server.",
                409,
            )
        try:
            return await provider.get_details(external_id)
        except ProviderNotFoundError as exc:
            raise NotFoundError(
                "metadata_not_found", "That metadata entry does not exist."
            ) from exc
        except ProviderError as exc:
            raise AppError(
                "provider_unavailable",
                f"{provider.display_name} is unavailable right now. {exc.message}",
                503,
            ) from exc

    async def candidates_for(
        self, query: str, match: MatchQuery
    ) -> tuple[list[tuple[Candidate, float]], list[ProviderOutcome]]:
        outcome = await self.search(query)
        scored = [
            (c, score_match(match, c.title, c.year, c.media_type)) for c in outcome.candidates
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored, outcome.providers
