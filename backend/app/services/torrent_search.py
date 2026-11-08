"""Searches torrent indexers and adds results as sources."""

from __future__ import annotations

import asyncio
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.logging import get_logger
from app.db.models import MediaItem
from app.domain.enums import JobKind
from app.providers.resilient import ProviderError
from app.providers.torrent_search.base import TorrentSearchProvider, TorrentSearchResult
from app.services.jobs import JobRunner
from app.services.sources import SourceService

log = get_logger(__name__)

_QUALITY_RE = re.compile(r"\b(2160|1080|720|480)p\b", re.IGNORECASE)
_QUALITY_SCORE = {"2160": 3, "1080": 2, "720": 1, "480": 0}


class TorrentSearchService:
    def __init__(
        self,
        providers: list[TorrentSearchProvider],
        sources: SourceService,
        sessions: async_sessionmaker[AsyncSession],
    ) -> None:
        self.providers = providers
        self.sources = sources
        self.sessions = sessions

    async def search(
        self, query: str, *, category: str | None = None
    ) -> tuple[list[TorrentSearchResult], list[str]]:
        results: list[TorrentSearchResult] = []
        unavailable: list[str] = []

        async def _run(provider: TorrentSearchProvider) -> None:
            try:
                found = await provider.search(query, category=category)
                results.extend(found)
            except ProviderError:
                unavailable.append(provider.display_name)
            except (OSError, ValueError, TypeError):
                log.warning("torrent_search_error", provider=provider.provider_id)
                unavailable.append(provider.display_name)

        await asyncio.gather(*[_run(p) for p in self.providers])
        results.sort(key=lambda r: r.seeders, reverse=True)
        return results, unavailable

    async def add_magnet(self, magnet_uri: str, *, media_id: str | None) -> tuple[str, bool]:
        source_id, created = await self.sources.import_magnet(
            magnet_uri, rights_confirmed=True, media_id=media_id
        )
        if created:
            await self.sources.start_inspection(source_id)
        return source_id, created

    @staticmethod
    def _pick_best(results: list[TorrentSearchResult]) -> TorrentSearchResult:
        """Pick the best result, preferring 1080p over raw seed count."""

        def score(r: TorrentSearchResult) -> tuple[int, int]:
            m = _QUALITY_RE.search(r.name)
            q = _QUALITY_SCORE.get(m.group(1), 1) if m else 1
            return (q, r.seeders)

        return max(results, key=score)

    async def auto_add_for_media(
        self, media_id: str, *, quality: str | None = None
    ) -> tuple[str | None, str | None]:
        """Searches for a title and adds the best result. Returns (source_id, error)."""
        async with self.sessions() as session:
            item = await session.scalar(
                select(MediaItem)
                .where(MediaItem.id == media_id)
                .options(selectinload(MediaItem.seasons))
            )
            if item is None:
                return None, "Title not found."
            title = item.title
            year = item.year
            is_series = item.media_type == "series"
            season_numbers = sorted(s.season_number for s in item.seasons) if is_series else []

        category = "series" if is_series else "movie"

        if is_series and season_numbers:
            return await self._auto_add_series(
                media_id, title, season_numbers, category, quality
            )

        query = f"{title} {year}" if year else title
        results, _ = await self.search(query, category=category)
        if not results:
            return None, "No torrents found."

        if quality:
            filtered = [r for r in results if quality.lower() in r.name.lower()]
            if filtered:
                results = filtered

        best = self._pick_best(results)
        source_id, _ = await self.add_magnet(best.magnet_uri, media_id=media_id)
        return source_id, None

    async def _auto_add_series(
        self,
        media_id: str,
        title: str,
        season_numbers: list[int],
        category: str,
        quality: str | None,
    ) -> tuple[str | None, str | None]:
        """Search and add one torrent per season."""
        added: list[str] = []
        for num in season_numbers:
            query = f"{title} S{num:02d}"
            results, _ = await self.search(query, category=category)
            if not results:
                continue
            if quality:
                filtered = [r for r in results if quality.lower() in r.name.lower()]
                if filtered:
                    results = filtered
            best = self._pick_best(results)
            source_id, _ = await self.add_magnet(best.magnet_uri, media_id=media_id)
            added.append(source_id)
        if not added:
            return None, "No torrents found for any season."
        return added[0], None


async def schedule_auto_source(
    jobs: JobRunner, search: TorrentSearchService, media_id: str
) -> None:
    if not search.providers:
        return

    async def work() -> str | None:
        source_id, error = await search.auto_add_for_media(media_id)
        if error:
            log.info("auto_source_skipped", media_id=media_id, reason=error)
            return error
        log.info("auto_source_added", media_id=media_id, source_id=source_id)
        return None

    await jobs.submit(JobKind.TORRENT_SEARCH, media_id, work)
