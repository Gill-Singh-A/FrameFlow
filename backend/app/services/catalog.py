"""Composes library data into the shapes the UI needs."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MediaItem, PlaybackProgress
from app.domain.enums import MediaType
from app.schemas.catalog import (
    Card,
    GenreCount,
    GenreRail,
    HomeResponse,
    MediaRail,
    Rail,
    RailProgress,
)
from app.services import app_settings, library, series
from app.services.artwork import artwork_url


def to_card(item: MediaItem, my_list: set[str], progress: PlaybackProgress | None = None) -> Card:
    return Card(
        id=item.id,
        media_type=MediaType(item.media_type),
        is_documentary=item.is_documentary,
        title=item.title,
        year=item.year,
        overview=item.overview,
        genres=item.genres_json,
        poster_url=artwork_url(item.poster_cache_key),
        backdrop_url=artwork_url(item.backdrop_cache_key),
        in_my_list=item.id in my_list,
        progress=progress_out(progress),
    )


def continue_card(entry: library.ContinueEntry, my_list: set[str]) -> Card:
    card = to_card(entry.item, my_list, entry.progress)
    if entry.episode is not None:
        card.episode_id = entry.episode.id
        card.episode_label = series.episode_label(entry.episode)
        card.episode_title = entry.episode.title
        card.is_up_next = entry.up_next
    return card


def progress_out(row: PlaybackProgress | None) -> RailProgress | None:
    if row is None or not row.duration_seconds:
        return None
    fraction = min(max(row.position_seconds / row.duration_seconds, 0.0), 1.0)
    return RailProgress(
        fraction=round(fraction, 4),
        position_seconds=row.position_seconds,
        duration_seconds=row.duration_seconds,
    )


def to_cards(items: Iterable[MediaItem], my_list: set[str]) -> list[Card]:
    return [to_card(item, my_list) for item in items]


def choose_featured(candidates: Sequence[MediaItem], today: datetime) -> MediaItem | None:
    """Rotates daily through titles with a backdrop. Never implies popularity."""
    if not candidates:
        return None
    return candidates[today.toordinal() % len(candidates)]


async def home(session: AsyncSession) -> HomeResponse:
    my_list = await library.my_list_ids(session)
    rails: list[Rail] = []

    def add(rail_id: str, title: str, cards: list[Card]) -> None:
        if cards:
            rails.append(MediaRail(id=rail_id, title=title, items=cards))

    resuming = await library.continue_watching(session)
    add(
        "continue-watching",
        "Continue Watching",
        [continue_card(entry, my_list) for entry in resuming],
    )
    add(
        "recently-added", "Recently Added", to_cards(await library.recently_added(session), my_list)
    )
    add(
        "movies", "Movies", to_cards(await library.items_of_type(session, MediaType.MOVIE), my_list)
    )
    add(
        "series",
        "Series",
        to_cards(await library.items_of_type(session, MediaType.SERIES), my_list),
    )
    add(
        "documentaries",
        "Documentaries",
        to_cards(await library.items_of_type(session, MediaType.DOCUMENTARY), my_list),
    )
    genres = await library.genre_counts(session)
    if genres:
        rails.append(
            GenreRail(
                id="genres",
                title="Genres",
                genres=[GenreCount(name=name, count=count) for name, count in genres],
            )
        )
    add("my-list", "My List", to_cards(await library.my_list_items(session), my_list))

    preferences = await app_settings.get_preferences(session)
    featured = None
    if preferences[app_settings.FEATURED_ENABLED]:
        rows = await session.scalars(
            select(MediaItem)
            .where(MediaItem.backdrop_cache_key.is_not(None))
            .order_by(MediaItem.created_at)
        )
        chosen = choose_featured(rows.all(), datetime.now(UTC))
        featured = to_card(chosen, my_list) if chosen else None

    total = await library.list_items(session, page=1, page_size=1)
    return HomeResponse(featured=featured, rails=rails, library_size=total[1])
