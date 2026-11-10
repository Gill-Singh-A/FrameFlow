"""The downloaded-media cache: how big it is, keeping it under its limit, clearing it.

Downloaded media is disposable: it can always be downloaded again, and the library,
sources, progress, and settings live elsewhere. Once the cache grows past
PLAYBACK_MAX_CACHE_GIB, the caches of titles played longest ago are deleted first.
A torrent that is open (playing or being inspected) is never touched, so an active
session can push usage past the limit until it stops.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import MediaSource, PlaybackSession
from app.services import app_settings
from app.torrent.engine import TorrentEngine

log = get_logger(__name__)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def disk_usage(path: Path) -> int:
    """Bytes actually allocated. Torrent files are sparse until their pieces arrive, so
    apparent sizes would overstate a half-downloaded film many times over."""
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_blocks * 512
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
            except OSError:
                continue
    return total


@dataclass(frozen=True, slots=True)
class SourceCache:
    source_id: str
    bytes: int
    known: bool  # False for a folder whose source was removed with its data kept
    active: bool
    last_used: datetime


@dataclass(frozen=True, slots=True)
class CacheReport:
    media_bytes: int
    conversion_bytes: int
    artwork_bytes: int
    backup_bytes: int
    limit_bytes: int
    sources: list[SourceCache] = field(default_factory=list)


class CacheManager:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        engine: TorrentEngine,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.engine = engine
        self._lock = asyncio.Lock()
        self.evicted_total = 0
        # Set from Settings -> Storage; None uses PLAYBACK_MAX_CACHE_GIB.
        self.limit_override_gib: float | None = None

    @property
    def default_limit_bytes(self) -> int:
        return int(self.settings.playback_max_cache_gib * 1024**3)

    @property
    def limit_bytes(self) -> int:
        if self.limit_override_gib is not None:
            return int(self.limit_override_gib * 1024**3)
        return self.default_limit_bytes

    async def load_limit(self) -> None:
        async with self.sessions() as session:
            preferences = await app_settings.get_preferences(session)
        value = preferences[app_settings.CACHE_LIMIT_GIB]
        valid = isinstance(value, int | float) and not isinstance(value, bool) and value >= 1
        self.limit_override_gib = float(value) if valid else None  # type: ignore[arg-type]

    async def set_limit(self, limit_gib: float | None) -> int:
        """Saves a new limit (None for the configured one) and applies it at once.
        Returns the bytes freed by applying it."""
        async with self.sessions() as session:
            await app_settings.set_preference(session, app_settings.CACHE_LIMIT_GIB, limit_gib)
        self.limit_override_gib = limit_gib
        log.info("cache_limit_changed", limit_gib=limit_gib)
        return await self.enforce()

    def _folder(self, source_id: str) -> Path:
        return self.settings.media_cache_dir / source_id

    def _resume(self, source_id: str) -> Path:
        return self.settings.torrent_state_dir / f"{source_id}.resume"

    async def _last_used(self) -> tuple[set[str], dict[str, datetime]]:
        async with self.sessions() as session:
            known = set(await session.scalars(select(MediaSource.id)))
            rows = await session.execute(
                select(
                    PlaybackSession.media_source_id, func.max(PlaybackSession.last_activity_at)
                ).group_by(PlaybackSession.media_source_id)
            )
        used = {
            source_id: (when if when.tzinfo else when.replace(tzinfo=UTC))
            for source_id, when in rows.all()
            if source_id and when
        }
        return known, used

    async def sources(self) -> list[SourceCache]:
        root = self.settings.media_cache_dir
        if not root.is_dir():
            return []
        known, used = await self._last_used()

        def scan() -> list[tuple[str, int, float]]:
            return [
                (entry.name, disk_usage(entry), entry.stat().st_mtime)
                for entry in root.iterdir()
                if entry.is_dir() and not entry.is_symlink()
            ]

        caches = []
        for name, size, mtime in await asyncio.to_thread(scan):
            fallback = datetime.fromtimestamp(mtime, UTC)
            caches.append(
                SourceCache(
                    source_id=name,
                    bytes=size,
                    known=name in known,
                    active=self.engine.is_active(name),
                    last_used=used.get(name, fallback),
                )
            )
        return sorted(caches, key=lambda c: c.last_used)

    async def report(self) -> CacheReport:
        caches = await self.sources()
        s = self.settings

        def sizes() -> tuple[int, int, int]:
            return disk_usage(s.hls_dir), disk_usage(s.artwork_dir), disk_usage(s.backups_dir)

        hls, artwork, backups = await asyncio.to_thread(sizes)
        return CacheReport(
            media_bytes=sum(c.bytes for c in caches),
            conversion_bytes=hls,
            artwork_bytes=artwork,
            backup_bytes=backups,
            limit_bytes=self.limit_bytes,
            sources=caches,
        )

    async def _delete(self, cache: SourceCache) -> bool:
        # Checked again at the moment of deletion: a session may have started since.
        if self.engine.is_active(cache.source_id):
            return False
        folder = self._folder(cache.source_id).resolve()
        if folder.parent != self.settings.media_cache_dir.resolve():
            return False

        def remove() -> None:
            shutil.rmtree(folder, ignore_errors=True)
            # Resume data describes pieces that are gone now.
            self._resume(cache.source_id).unlink(missing_ok=True)

        await asyncio.to_thread(remove)
        return True

    async def enforce(self) -> int:
        """Deletes the least recently played inactive caches until under the limit.
        Returns the bytes freed."""
        async with self._lock:
            caches = await self.sources()
            total = sum(c.bytes for c in caches)
            freed = 0
            for cache in caches:  # oldest first
                if total - freed <= self.limit_bytes:
                    break
                if cache.active or cache.bytes == 0:
                    continue
                if await self._delete(cache):
                    freed += cache.bytes
                    log.info("cache_evicted", source_id=cache.source_id, bytes=cache.bytes)
            self.evicted_total += freed
            if total - freed > self.limit_bytes:
                log.warning("cache_over_limit", bytes=total - freed, limit=self.limit_bytes)
            return freed

    async def clear(self, source_id: str | None = None) -> tuple[int, int]:
        """The explicit Clear action: deletes downloaded media for one source, or for
        every source not in use. Returns (bytes freed, caches skipped as in use)."""
        async with self._lock:
            caches = [
                c for c in await self.sources() if source_id is None or c.source_id == source_id
            ]
            freed = skipped = 0
            for cache in caches:
                if cache.active or not await self._delete(cache):
                    skipped += 1
                    continue
                freed += cache.bytes
            log.info("cache_cleared", bytes=freed, skipped=skipped, scope=source_id or "all")
            return freed, skipped
