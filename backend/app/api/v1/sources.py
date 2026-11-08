from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response, status

from app.api.deps import ContainerDep, PageParam, PageSizeParam
from app.api.v1.catalog import provider_statuses, result_fields
from app.core.errors import AppError
from app.db.models import MediaSource, PlaybackSession
from app.domain.sources import USER_PROVIDER_ID
from app.media.formats import format_for
from app.providers.catalog.base import CatalogQuery
from app.providers.resilient import ProviderError
from app.schemas.catalog import CandidatesResponse, MatchCandidate
from app.schemas.common import Page
from app.schemas.sources import (
    AttachRequest,
    CatalogImportRequest,
    CatalogProviderOut,
    CatalogResult,
    CatalogSearchResponse,
    ImportResponse,
    MagnetImportRequest,
    SelectFilesRequest,
    SourceFileOut,
    SourceHealth,
    SourceOut,
)

router = APIRouter(prefix="/sources", tags=["sources"])

SourceId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]
MediaIdParam = Annotated[str | None, Query(pattern=r"^[0-9a-f-]{36}$")]
BITTORRENT_TYPE = "application/x-bittorrent"


def provider_name(container: ContainerDep, provider_id: str) -> str:
    if provider_id == USER_PROVIDER_ID:
        return "You"
    return container.catalog.known.get(provider_id, provider_id)


async def _health(
    container: ContainerDep, source: MediaSource, last: PlaybackSession | None
) -> SourceHealth:
    active = container.engine_torrent.is_active(source.id)
    downloading = container.sources.is_downloading(source.id)
    progress: float | None = None
    live_rate: int | None = None
    live_peers: int | None = None

    if active:
        status = await container.sources.download_status(source.id)
        if status:
            progress = status.progress
            live_rate = status.download_rate
            live_peers = status.peers

    diagnostics = last.diagnostics_json if last else {}
    rate = live_rate if live_rate is not None else diagnostics.get("download_rate")
    peers = live_peers if live_peers is not None else diagnostics.get("peers")
    message = diagnostics.get("message")
    return SourceHealth(
        active=active,
        downloading=downloading,
        download_progress=progress,
        last_status=last.status if last else None,
        last_played_at=last.last_activity_at if last else None,
        download_rate=rate if isinstance(rate, int) else None,
        peers=peers if isinstance(peers, int) else None,
        message=message if isinstance(message, str) else None,
    )


async def outs(container: ContainerDep, sources: Sequence[MediaSource]) -> list[SourceOut]:
    last = await container.sources.last_playback([s.id for s in sources])
    return [await to_out(container, s, last.get(s.id)) for s in sources]


async def out(container: ContainerDep, source: MediaSource) -> SourceOut:
    return (await outs(container, [source]))[0]


async def to_out(
    container: ContainerDep, source: MediaSource, last: PlaybackSession | None = None
) -> SourceOut:
    return SourceOut(
        id=source.id,
        media_id=source.media_item_id,
        media_title=source.media_item.title if source.media_item else None,
        provider_id=source.provider_id,
        provider_name=provider_name(container, source.provider_id),
        kind=source.source_kind,
        display_name=source.display_name,
        info_hash=source.info_hash,
        authorization_state=container.sources.effective_state(source),
        rights_confirmation_at=source.rights_confirmation_at,
        rights_statement=source.rights_statement,
        rights_url=source.rights_url,
        availability_status=source.availability_status,
        status_message=source.status_message,
        last_checked_at=source.last_checked_at,
        total_size_bytes=source.total_size_bytes,
        file_count=source.file_count,
        hidden_file_count=source.hidden_file_count,
        metadata_match_confidence=source.metadata_match_confidence,
        health=await _health(container, source, last),
        files=[
            SourceFileOut(
                index=file.torrent_file_index,
                path=file.relative_path,
                size_bytes=file.size_bytes,
                media_kind=file.media_kind,
                season=file.parsed_season,
                episode=file.parsed_episode,
                episode_id=file.episode_id,
                is_selected=file.is_selected,
                content_type=format_for(file.relative_path).content_type,
                playability=format_for(file.relative_path).playability,
            )
            for file in source.files
        ],
        created_at=source.created_at,
    )


async def _read_limited(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    too_large = AppError("torrent_too_large", "This torrent file is too large.", 413)
    if declared and declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise too_large
    return bytes(body)


@router.get("/providers")
async def providers(container: ContainerDep) -> list[CatalogProviderOut]:
    rows = []
    for provider_id, display_name in container.catalog.known.items():
        provider = container.catalog.get(provider_id)
        rows.append(
            CatalogProviderOut(
                id=provider_id,
                display_name=display_name,
                enabled=provider is not None,
                source_policy=provider.source_policy if provider else None,
            )
        )
    return rows


@router.get("/search")
async def search_catalogs(
    container: ContainerDep, q: Annotated[str, Query(min_length=1, max_length=200)]
) -> CatalogSearchResponse:
    """Searches enabled, allow-listed catalogs only."""
    container.search_limiter.check()
    results: list[CatalogResult] = []
    unavailable: list[str] = []
    for provider in container.catalog.enabled:
        try:
            found = await provider.search(CatalogQuery(q))
        except ProviderError:
            unavailable.append(provider.display_name)
            continue
        results.extend(
            CatalogResult(
                provider_id=c.provider_id,
                provider_name=provider.display_name,
                source_id=c.source_id,
                title=c.title,
                year=c.year,
                description=c.description,
                rights_statement=c.rights_statement,
                rights_url=c.rights_url,
            )
            for c in found
        )
    return CatalogSearchResponse(results=results, unavailable=unavailable)


@router.get("")
async def list_sources(
    container: ContainerDep,
    page: PageParam = 1,
    page_size: PageSizeParam = 50,
    media_id: MediaIdParam = None,
) -> Page[SourceOut]:
    rows, total = await container.sources.list_sources(
        page=page, page_size=page_size, media_id=media_id
    )
    return Page(items=await outs(container, rows), total=total, page=page, page_size=page_size)


def _import_status(response: Response, created: bool) -> None:
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK


@router.post(
    "/import/torrent",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {BITTORRENT_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def import_torrent(
    container: ContainerDep,
    request: Request,
    response: Response,
    rights_confirmed: bool = False,
    media_id: MediaIdParam = None,
) -> ImportResponse:
    """Parses a `.torrent` offline. The body is the file. No peer is contacted."""
    container.import_limiter.check()
    data = await _read_limited(request, container.settings.torrent_max_metadata_bytes)
    source_id, created = await container.sources.import_torrent(
        data, rights_confirmed=rights_confirmed, media_id=media_id
    )
    _import_status(response, created)
    return ImportResponse(id=source_id, created=created)


@router.post("/import/magnet")
async def import_magnet(
    container: ContainerDep, body: MagnetImportRequest, response: Response
) -> ImportResponse:
    """Stores a validated magnet link. Nothing contacts a swarm until Inspect."""
    container.import_limiter.check()
    source_id, created = await container.sources.import_magnet(
        body.magnet_uri, rights_confirmed=body.rights_confirmed, media_id=body.media_id
    )
    _import_status(response, created)
    return ImportResponse(id=source_id, created=created)


@router.post("/import/catalog")
async def import_catalog(
    container: ContainerDep, body: CatalogImportRequest, response: Response
) -> ImportResponse:
    container.import_limiter.check()
    source_id, created = await container.sources.import_catalog(
        body.provider_id, body.source_id, media_id=body.media_id
    )
    _import_status(response, created)
    return ImportResponse(id=source_id, created=created)


@router.get("/{source_id}")
async def get_source(container: ContainerDep, source_id: SourceId) -> SourceOut:
    return await out(container, await container.sources.get(source_id))


@router.post("/{source_id}/inspect", status_code=status.HTTP_202_ACCEPTED)
async def inspect(container: ContainerDep, source_id: SourceId) -> SourceOut:
    """Fetches metadata from the swarm for a magnet. It never downloads media."""
    await container.sources.start_inspection(source_id)
    return await out(container, await container.sources.get(source_id))


@router.post("/{source_id}/select-files")
async def select_files(
    container: ContainerDep, source_id: SourceId, body: SelectFilesRequest
) -> SourceOut:
    await container.sources.select_files(source_id, body.file_indices)
    return await out(container, await container.sources.get(source_id))


@router.get("/{source_id}/metadata/candidates")
async def candidates(
    container: ContainerDep,
    source_id: SourceId,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
) -> CandidatesResponse:
    container.search_limiter.check()
    scored, outcomes = await container.sources.candidates(source_id, q)
    return CandidatesResponse(
        candidates=[
            MatchCandidate(**result_fields(container, candidate, None), confidence=confidence)
            for candidate, confidence in scored[:20]
        ],
        providers=provider_statuses(container, outcomes),
    )


@router.post("/{source_id}/attach")
async def attach(container: ContainerDep, source_id: SourceId, body: AttachRequest) -> SourceOut:
    """Links a source to a title. This changes metadata only and starts nothing."""
    if body.media_id:
        await container.sources.attach(source_id, body.media_id, 1.0)
    elif body.provider and body.external_id:
        await container.sources.attach_from_provider(source_id, body.provider, body.external_id)
    else:
        raise AppError("invalid_attach", "Choose a title to attach.", 422)
    return await out(container, await container.sources.get(source_id))


@router.post("/{source_id}/download", status_code=status.HTTP_202_ACCEPTED)
async def start_download(container: ContainerDep, source_id: SourceId) -> SourceOut:
    """Starts downloading this source's video files in the background."""
    await container.sources.start_download(source_id)
    return await out(container, await container.sources.get(source_id))


@router.delete("/{source_id}/download", status_code=status.HTTP_204_NO_CONTENT)
async def stop_download(container: ContainerDep, source_id: SourceId) -> None:
    """Stops the background download. Resume data is saved."""
    playing = container.playback.is_playing(source_id)
    await container.sources.stop_download(source_id, keep_active=playing)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_source(
    container: ContainerDep, source_id: SourceId, delete_data: bool = False
) -> None:
    """Removes the association. Cached data goes only with `delete_data=true`."""
    await container.sources.remove(source_id, delete_data=delete_data)
