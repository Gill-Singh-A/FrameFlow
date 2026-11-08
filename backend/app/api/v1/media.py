from __future__ import annotations

import contextlib
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response, status

from app.api.deps import ContainerDep, PageParam, PageSizeParam, SessionDep
from app.api.v1.catalog import provider_statuses, result_fields
from app.api.v1.sources import outs
from app.core.errors import AppError
from app.db.models import MediaItem, PlaybackProgress
from app.domain.enums import MediaType
from app.domain.matching import MatchQuery
from app.schemas.catalog import (
    AddToLibraryRequest,
    AddToLibraryResponse,
    CandidatesResponse,
    Card,
    ConfirmMatchRequest,
    CreditOut,
    EpisodeOut,
    ExternalRating,
    MatchCandidate,
    MediaDetail,
    MetadataMatch,
    MyListRequest,
    MyListResponse,
    SeasonOut,
    UpNextOut,
)
from app.schemas.common import Page
from app.services import app_settings, catalog, library, series
from app.services.artwork import artwork_url, schedule_artwork
from app.services.torrent_search import schedule_auto_source

router = APIRouter(prefix="/media", tags=["media"])

MediaId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


def _up_next(item: MediaItem, progress: list[PlaybackProgress]) -> UpNextOut | None:
    if item.media_type != "series":
        return None
    found = series.up_next(item, progress)
    if found is None:
        return None
    episode = found.episode
    return UpNextOut(
        episode_id=episode.id,
        season_number=episode.season.season_number,
        episode_number=episode.episode_number,
        label=series.episode_label(episode),
        title=episode.title,
        resume=found.resume,
        position_seconds=found.position_seconds,
    )


async def _detail(
    container: ContainerDep,
    item: MediaItem,
    my_list: set[str],
    progress: list[PlaybackProgress],
) -> MediaDetail:
    sources, _ = await container.sources.list_sources(page=1, page_size=100, media_id=item.id)
    by_episode = {p.episode_id: p for p in progress if p.episode_id}
    title_progress = next((p for p in progress if p.episode_id is None), None)
    seasons = [
        SeasonOut(
            id=season.id,
            season_number=season.season_number,
            title=season.title,
            overview=season.overview,
            air_date=season.air_date,
            poster_url=artwork_url(season.poster_cache_key),
            episodes=[
                EpisodeOut(
                    id=episode.id,
                    episode_number=episode.episode_number,
                    title=episode.title,
                    overview=episode.overview,
                    air_date=episode.air_date,
                    runtime_seconds=episode.runtime_seconds,
                    still_url=artwork_url(episode.still_cache_key),
                    progress=catalog.progress_out(by_episode.get(episode.id)),
                    is_watched=bool((row := by_episode.get(episode.id)) and row.is_watched),
                )
                for episode in season.episodes
            ],
        )
        for season in item.seasons
    ]
    provider = container.registry.get(item.metadata_provider or "")
    rating = None
    if item.external_rating is not None and item.external_rating_source:
        rating = ExternalRating(
            value=item.external_rating,
            source=item.external_rating_source,
            retrieved_at=item.external_rating_retrieved_at,
        )
    return MediaDetail(
        **catalog.to_card(item, my_list, title_progress).model_dump(),
        original_title=item.original_title,
        release_date=item.release_date,
        runtime_seconds=item.runtime_seconds,
        languages=item.languages_json,
        credits=[CreditOut(**credit) for credit in item.credits_json],
        age_rating=item.age_rating,
        rating=rating,
        seasons=seasons,
        up_next=_up_next(item, progress),
        sources=await outs(container, sources),
        metadata=MetadataMatch(
            provider=item.metadata_provider,
            external_id=item.metadata_external_id,
            confidence=item.metadata_match_confidence,
            attribution=provider.attribution if provider else None,
        ),
        created_at=item.created_at,
    )


@router.get("")
async def list_media(
    session: SessionDep,
    page: PageParam = 1,
    page_size: PageSizeParam = 40,
    media_type: Annotated[
        Literal["movie", "series", "documentary"] | None, Query(alias="type")
    ] = None,
    genre: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[Card]:
    items, total = await library.list_items(
        session, page=page, page_size=page_size, media_type=media_type, genre=genre
    )
    my_list = await library.my_list_ids(session)
    return Page(items=catalog.to_cards(items, my_list), total=total, page=page, page_size=page_size)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_to_library(
    container: ContainerDep,
    session: SessionDep,
    body: AddToLibraryRequest,
    response: Response,
) -> AddToLibraryResponse:
    """Adds a title's description to the library. This never fetches any media."""
    container.import_limiter.check()
    existing = await library.find_by_external(session, body.provider, body.external_id)
    if existing:
        response.status_code = status.HTTP_200_OK
        return AddToLibraryResponse(id=existing.id, created=False)
    details = await container.metadata.details(body.provider, body.external_id)
    item, created = await library.add_from_details(session, details)
    if created:
        await schedule_artwork(
            container.jobs, container.artwork, item.id, library.artwork_refs(details)
        )
        prefs = await app_settings.get_preferences(session)
        auto_pref = prefs[app_settings.AUTO_SOURCE_ENABLED]
        config_default = container.settings.torrent_search_auto_source
        auto_on = auto_pref if isinstance(auto_pref, bool) else config_default
        if auto_on:
            await schedule_auto_source(container.jobs, container.torrent_search, item.id)
    else:
        response.status_code = status.HTTP_200_OK
    return AddToLibraryResponse(id=item.id, created=created)


@router.get("/{media_id}")
async def get_media(container: ContainerDep, session: SessionDep, media_id: MediaId) -> MediaDetail:
    item = await library.get_item(session, media_id)
    my_list = await library.my_list_ids(session)
    progress = await library.progress_for_item(session, media_id)
    return await _detail(container, item, my_list, list(progress))


@router.delete("/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_media(
    container: ContainerDep, session: SessionDep, media_id: MediaId
) -> None:
    """Removes a title, its sources, and its progress from the library."""
    sources, _ = await container.sources.list_sources(page=1, page_size=500, media_id=media_id)
    for source in sources:
        with contextlib.suppress(AppError):
            await container.sources.remove(source.id, delete_data=True)
    await library.remove_item(session, media_id)


@router.get("/{media_id}/metadata/candidates")
async def match_candidates(
    container: ContainerDep,
    session: SessionDep,
    media_id: MediaId,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
) -> CandidatesResponse:
    container.search_limiter.check()
    item = await library.get_item(session, media_id)
    query = MatchQuery(
        title=q or item.title, year=None if q else item.year, media_type=MediaType(item.media_type)
    )
    scored, outcomes = await container.metadata.candidates_for(query.title, query)
    return CandidatesResponse(
        candidates=[
            MatchCandidate(
                **result_fields(container, candidate, None),
                confidence=confidence,
            )
            for candidate, confidence in scored[:20]
        ],
        providers=provider_statuses(container, outcomes),
    )


@router.post("/{media_id}/metadata/match")
async def confirm_match(
    container: ContainerDep,
    session: SessionDep,
    media_id: MediaId,
    body: ConfirmMatchRequest,
) -> MediaDetail:
    container.import_limiter.check()
    await library.get_item(session, media_id)
    details = await container.metadata.details(body.provider, body.external_id)
    item = await library.replace_match(session, media_id, details, confidence=body.confidence)
    await schedule_artwork(
        container.jobs, container.artwork, item.id, library.artwork_refs(details)
    )
    my_list = await library.my_list_ids(session)
    progress = await library.progress_for_item(session, media_id)
    await container.sources.remap_for_media(media_id)
    return await _detail(container, item, my_list, list(progress))


@router.post("/{media_id}/my-list")
async def update_my_list(
    session: SessionDep, media_id: MediaId, body: MyListRequest
) -> MyListResponse:
    await library.set_in_my_list(session, media_id, in_list=body.in_list)
    return MyListResponse(in_my_list=body.in_list)
