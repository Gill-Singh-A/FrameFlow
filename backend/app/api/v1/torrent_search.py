from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.api.deps import ContainerDep
from app.core.errors import AppError
from app.schemas.sources import ImportResponse
from app.schemas.torrent_search import (
    AutoSearchRequest,
    TorrentSearchAddRequest,
    TorrentSearchResponse,
    TorrentSearchResultOut,
)

router = APIRouter(prefix="/torrent-search", tags=["torrent-search"])

MediaIdParam = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


@router.get("")
async def search_torrents(
    container: ContainerDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    category: Annotated[str | None, Query(max_length=20)] = None,
) -> TorrentSearchResponse:
    container.search_limiter.check()
    if not container.torrent_search.providers:
        raise AppError(
            "torrent_search_disabled",
            "No torrent search providers are enabled. Set TORRENT_SEARCH_PIRATEBAY_ENABLED=true "
            "or similar in your .env.",
            404,
        )
    results, unavailable = await container.torrent_search.search(q, category=category)
    provider_names = {p.provider_id: p.display_name for p in container.torrent_search.providers}
    return TorrentSearchResponse(
        results=[
            TorrentSearchResultOut(
                provider_id=r.provider_id,
                provider_name=provider_names.get(r.provider_id, r.provider_id),
                name=r.name,
                info_hash=r.info_hash,
                magnet_uri=r.magnet_uri,
                size_bytes=r.size_bytes,
                seeders=r.seeders,
                leechers=r.leechers,
                category=r.category,
            )
            for r in results[:50]
        ],
        unavailable=unavailable,
    )


@router.post("/add")
async def add_torrent_result(
    container: ContainerDep, body: TorrentSearchAddRequest
) -> ImportResponse:
    container.import_limiter.check()
    source_id, created = await container.torrent_search.add_magnet(
        body.magnet_uri, media_id=body.media_id
    )
    return ImportResponse(id=source_id, created=created)


@router.post("/auto/{media_id}")
async def auto_search(
    container: ContainerDep,
    media_id: MediaIdParam,
    body: AutoSearchRequest | None = None,
) -> ImportResponse:
    container.import_limiter.check()
    if not container.torrent_search.providers:
        raise AppError(
            "torrent_search_disabled",
            "No torrent search providers are enabled.",
            404,
        )
    source_id, error = await container.torrent_search.auto_add_for_media(
        media_id, quality=body.quality if body else None
    )
    if source_id is None:
        raise AppError("auto_search_failed", error or "No results found.", 404)
    return ImportResponse(id=source_id, created=True)
