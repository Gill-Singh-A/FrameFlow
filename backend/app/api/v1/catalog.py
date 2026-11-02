from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import ContainerDep, SessionDep
from app.providers.metadata.base import Candidate
from app.schemas.catalog import (
    HomeResponse,
    ProviderSearchStatus,
    SearchResponse,
    SearchResult,
)
from app.services import catalog, library
from app.services.artwork import artwork_url, scoped_ref
from app.services.metadata import CandidateFilters, ProviderOutcome

router = APIRouter(prefix="/catalog", tags=["catalog"])

TypeFilter = Literal["movie", "series", "documentary"]


def provider_statuses(
    container: ContainerDep, outcomes: list[ProviderOutcome]
) -> list[ProviderSearchStatus]:
    reported = {o.provider: o for o in outcomes}
    statuses = []
    for provider in container.registry.all:
        outcome = reported.get(provider.provider_id)
        if outcome:
            statuses.append(
                ProviderSearchStatus(
                    provider=provider.provider_id,
                    display_name=provider.display_name,
                    status=outcome.status,
                    message=outcome.message,
                )
            )
        elif not provider.configured:
            statuses.append(
                ProviderSearchStatus(
                    provider=provider.provider_id,
                    display_name=provider.display_name,
                    status="not_configured",
                )
            )
    return statuses


def result_fields(
    container: ContainerDep, candidate: Candidate, media_id: str | None
) -> dict[str, object]:
    provider = container.registry.get(candidate.provider)
    return {
        "provider": candidate.provider,
        "provider_name": provider.display_name if provider else candidate.provider,
        "external_id": candidate.external_id,
        "media_type": candidate.media_type,
        "is_documentary": candidate.is_documentary,
        "title": candidate.title,
        "year": candidate.year,
        "overview": candidate.overview,
        "language": candidate.language,
        "genres": list(candidate.genres),
        "poster_url": artwork_url(scoped_ref(candidate.provider, candidate.poster_ref)),
        "media_id": media_id,
    }


@router.get("/home")
async def home(session: SessionDep) -> HomeResponse:
    return await catalog.home(session)


@router.get("/search")
async def search(
    container: ContainerDep,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    media_type: Annotated[TypeFilter | None, Query(alias="type")] = None,
    genre: Annotated[str | None, Query(max_length=64)] = None,
    year: Annotated[int | None, Query(ge=1870, le=2200)] = None,
    language: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
) -> SearchResponse:
    container.search_limiter.check()
    my_list = await library.my_list_ids(session)
    rows = await session.scalars(
        library.library_query(
            media_type=media_type, genre=genre, year=year, language=language, query=q
        ).limit(50)
    )
    local = list(rows.all())
    local_ids = {item.id for item in local}

    outcome = await container.metadata.search(q)
    filters = CandidateFilters(media_type, genre, year, language)
    discovered = []
    for candidate in outcome.candidates:
        if not filters.accepts(candidate):
            continue
        existing = await library.find_by_external(
            session, candidate.provider, candidate.external_id
        )
        discovered.append(
            SearchResult(**result_fields(container, candidate, existing.id if existing else None))
        )

    return SearchResponse(
        query=q,
        library=catalog.to_cards(local, my_list),
        discovered=[d for d in discovered if d.media_id not in local_ids],
        providers=provider_statuses(container, outcome.providers),
    )
