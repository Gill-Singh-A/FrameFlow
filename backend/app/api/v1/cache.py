"""Downloaded-media cache: usage, and the explicit Clear action."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import ContainerDep, SessionDep
from app.db.models import MediaItem, MediaSource
from app.schemas.system import (
    CacheLimitRequest,
    CacheOut,
    ClearCacheRequest,
    ClearCacheResponse,
    SourceCacheOut,
)

router = APIRouter(prefix="/cache", tags=["cache"])


@router.get("")
async def cache_usage(container: ContainerDep, session: SessionDep) -> CacheOut:
    report = await container.cache.report()
    rows = await session.execute(
        select(MediaSource.id, MediaSource.display_name, MediaItem.title).outerjoin(
            MediaItem, MediaItem.id == MediaSource.media_item_id
        )
    )
    names = {source_id: (name, title) for source_id, name, title in rows.all()}
    return CacheOut(
        media_bytes=report.media_bytes,
        conversion_bytes=report.conversion_bytes,
        artwork_bytes=report.artwork_bytes,
        backup_bytes=report.backup_bytes,
        limit_bytes=report.limit_bytes,
        default_limit_bytes=container.cache.default_limit_bytes,
        limit_is_default=container.cache.limit_override_gib is None,
        sources=[
            SourceCacheOut(
                source_id=c.source_id,
                name=names.get(c.source_id, (None, None))[0],
                title=names.get(c.source_id, (None, None))[1],
                bytes=c.bytes,
                active=c.active,
                last_used=c.last_used,
            )
            for c in reversed(report.sources)  # most recently used first
        ],
    )


@router.put("/limit")
async def set_cache_limit(
    container: ContainerDep, session: SessionDep, body: CacheLimitRequest
) -> CacheOut:
    """Changes the downloaded-media limit and applies it straight away: caches over
    it are removed, oldest-played first, never one in use."""
    await container.cache.set_limit(body.limit_gib)
    return await cache_usage(container, session)


@router.post("/clear")
async def clear_cache(container: ContainerDep, body: ClearCacheRequest) -> ClearCacheResponse:
    """Deletes downloaded media only. Library, sources, progress, and settings stay;
    anything playing is skipped. The UI confirms first."""
    freed, skipped = await container.cache.clear(body.source_id)
    return ClearCacheResponse(freed_bytes=freed, skipped_in_use=skipped)
