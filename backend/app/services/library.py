"""Library contents: adding, correcting, removing, and listing titles."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, delete, exists, func, literal_column, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError, NotFoundError
from app.db.models import (
    LOCAL_PROFILE_ID,
    Episode,
    MediaItem,
    MyListEntry,
    PlaybackProgress,
    Season,
)
from app.domain.enums import MediaType
from app.domain.matching import fold
from app.providers.metadata.base import Details
from app.services import series
from app.services.artwork import scoped_ref


def build_search_text(details: Details) -> str:
    people = (credit.name for credit in details.credits)
    return fold(" | ".join(filter(None, [details.title, details.original_title, *people])))


def apply_details(item: MediaItem, details: Details, confidence: float) -> None:
    item.media_type = details.media_type
    item.is_documentary = details.is_documentary
    item.title = details.title
    item.original_title = details.original_title
    item.overview = details.overview
    item.release_date = details.release_date
    item.year = details.year
    item.runtime_seconds = details.runtime_seconds
    item.genres_json = list(details.genres)
    item.languages_json = list(details.languages)
    item.credits_json = [asdict(credit) for credit in details.credits]
    item.poster_cache_key = scoped_ref(details.provider, details.poster_ref)
    item.backdrop_cache_key = scoped_ref(details.provider, details.backdrop_ref)
    item.age_rating = details.age_rating
    item.external_rating = details.rating
    item.external_rating_source = details.rating_source if details.rating is not None else None
    item.external_rating_retrieved_at = datetime.now(UTC) if details.rating is not None else None
    item.metadata_provider = details.provider
    item.metadata_external_id = details.external_id
    item.metadata_match_confidence = confidence
    item.search_text = build_search_text(details)


def build_seasons(details: Details) -> list[Season]:
    provider = details.provider
    return [
        Season(
            season_number=season.number,
            title=season.title,
            overview=season.overview,
            air_date=season.air_date,
            poster_cache_key=scoped_ref(provider, season.poster_ref),
            metadata_external_id=season.external_id,
            episodes=[
                Episode(
                    episode_number=episode.number,
                    title=episode.title,
                    overview=episode.overview,
                    air_date=episode.air_date,
                    runtime_seconds=episode.runtime_seconds,
                    still_cache_key=scoped_ref(provider, episode.still_ref),
                    metadata_external_id=episode.external_id,
                )
                for episode in season.episodes
            ],
        )
        for season in details.seasons
    ]


def artwork_refs(details: Details) -> list[str]:
    provider = details.provider
    refs = [details.poster_ref, details.backdrop_ref]
    for season in details.seasons:
        refs.append(season.poster_ref)
        refs.extend(episode.still_ref for episode in season.episodes)
    return [scoped for ref in refs if (scoped := scoped_ref(provider, ref))]


async def find_by_external(
    session: AsyncSession, provider: str, external_id: str
) -> MediaItem | None:
    return await session.scalar(
        select(MediaItem).where(
            MediaItem.metadata_provider == provider,
            MediaItem.metadata_external_id == external_id,
        )
    )


async def add_from_details(
    session: AsyncSession, details: Details, *, confidence: float = 1.0
) -> tuple[MediaItem, bool]:
    """Adds a title. Returns (item, created). Adding the same title twice is a no-op."""
    existing = await find_by_external(session, details.provider, details.external_id)
    if existing:
        return existing, False
    item = MediaItem()
    apply_details(item, details, confidence)
    item.seasons = build_seasons(details)
    session.add(item)
    try:
        await session.commit()
    except IntegrityError:  # a concurrent add of the same title won the race
        await session.rollback()
        existing = await find_by_external(session, details.provider, details.external_id)
        if existing is None:
            raise
        return existing, False
    return item, True


async def replace_match(
    session: AsyncSession, item_id: str, details: Details, *, confidence: float = 1.0
) -> MediaItem:
    """Re-points a title at a corrected match. The title's ID and My List entry survive."""
    item = await get_item(session, item_id)
    duplicate = await find_by_external(session, details.provider, details.external_id)
    if duplicate and duplicate.id != item.id:
        raise AppError(
            "metadata_match_conflict",
            "Another library title already uses this match.",
            409,
        )
    # Episode rows are rebuilt, and episode progress is keyed to them, so it would be
    # orphaned or wrong against a different title's episodes.
    if await _has_episode_progress(session, item.id):
        raise AppError(
            "metadata_match_has_progress",
            "This series has watch progress, so its match cannot be changed.",
            409,
        )
    item.seasons.clear()
    await session.flush()
    apply_details(item, details, confidence)
    item.seasons.extend(build_seasons(details))
    await session.commit()
    return await get_item(session, item_id)


async def _has_episode_progress(session: AsyncSession, item_id: str) -> bool:
    count = await session.scalar(
        select(func.count())
        .select_from(PlaybackProgress)
        .where(PlaybackProgress.media_item_id == item_id, PlaybackProgress.episode_id.is_not(None))
    )
    return bool(count)


async def get_item(session: AsyncSession, item_id: str) -> MediaItem:
    item = await session.scalar(
        select(MediaItem)
        .where(MediaItem.id == item_id)
        .options(selectinload(MediaItem.seasons).selectinload(Season.episodes))
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise NotFoundError("media_not_found", "This title is not in your library.")
    return item


async def remove_item(session: AsyncSession, item_id: str) -> None:
    item = await session.get(MediaItem, item_id)
    if item is None:
        raise NotFoundError("media_not_found", "This title is not in your library.")
    await session.execute(
        delete(PlaybackProgress).where(PlaybackProgress.media_item_id == item_id)
    )
    await session.delete(item)
    await session.commit()


def type_condition(media_type: str) -> ColumnElement[bool]:
    if media_type == "documentary":
        return MediaItem.is_documentary.is_(True)
    return MediaItem.media_type == media_type


def _json_contains(column: str, parameter: str) -> ColumnElement[bool]:
    # `column` is a fixed name supplied by this module; the value is always bound.
    return exists(
        select(literal_column("1"))
        .select_from(text(f"json_each(media_items.{column})"))
        .where(text(f"json_each.value = :{parameter}"))
    )


def library_query(
    *,
    media_type: str | None = None,
    genre: str | None = None,
    year: int | None = None,
    language: str | None = None,
    query: str | None = None,
) -> Select[MediaItem]:
    statement = select(MediaItem)
    if media_type:
        statement = statement.where(type_condition(media_type))
    if genre:
        statement = statement.where(_json_contains("genres_json", "genre")).params(genre=genre)
    if year:
        statement = statement.where(MediaItem.year == year)
    if language:
        statement = statement.where(_json_contains("languages_json", "language")).params(
            language=language
        )
    if query:
        folded = fold(query)
        escaped = folded.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(MediaItem.search_text.like(f"%{escaped}%", escape="\\"))
    return statement


async def list_items(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
    media_type: str | None = None,
    genre: str | None = None,
    year: int | None = None,
    language: str | None = None,
    query: str | None = None,
) -> tuple[Sequence[MediaItem], int]:
    base = library_query(
        media_type=media_type, genre=genre, year=year, language=language, query=query
    )
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = await session.scalars(
        base.order_by(MediaItem.created_at.desc(), MediaItem.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return rows.all(), total or 0


async def genre_counts(session: AsyncSession) -> list[tuple[str, int]]:
    rows = await session.scalars(select(MediaItem.genres_json))
    counter = Counter(genre for genres in rows for genre in genres)
    return sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))


async def my_list_ids(session: AsyncSession) -> set[str]:
    rows = await session.scalars(
        select(MyListEntry.media_item_id).where(MyListEntry.profile_id == LOCAL_PROFILE_ID)
    )
    return set(rows)


async def set_in_my_list(session: AsyncSession, item_id: str, *, in_list: bool) -> None:
    if await session.get(MediaItem, item_id) is None:
        raise NotFoundError("media_not_found", "This title is not in your library.")
    if in_list:
        key = {"profile_id": LOCAL_PROFILE_ID, "media_item_id": item_id}
        if await session.get(MyListEntry, key) is None:
            session.add(MyListEntry(**key))
    else:
        await session.execute(
            delete(MyListEntry).where(
                MyListEntry.profile_id == LOCAL_PROFILE_ID,
                MyListEntry.media_item_id == item_id,
            )
        )
    await session.commit()


async def my_list_items(session: AsyncSession, limit: int = 100) -> Sequence[MediaItem]:
    rows = await session.scalars(
        select(MediaItem)
        .join(MyListEntry, MyListEntry.media_item_id == MediaItem.id)
        .where(MyListEntry.profile_id == LOCAL_PROFILE_ID)
        .order_by(MyListEntry.added_at.desc())
        .limit(limit)
    )
    return rows.all()


async def recently_added(session: AsyncSession, limit: int = 24) -> Sequence[MediaItem]:
    rows = await session.scalars(
        select(MediaItem).order_by(MediaItem.created_at.desc()).limit(limit)
    )
    return rows.all()


async def items_of_type(
    session: AsyncSession, media_type: MediaType, limit: int = 24
) -> Sequence[MediaItem]:
    rows = await session.scalars(
        library_query(media_type=media_type).order_by(MediaItem.created_at.desc()).limit(limit)
    )
    return rows.all()


@dataclass(frozen=True, slots=True)
class ContinueEntry:
    item: MediaItem
    progress: PlaybackProgress | None  # None for a series' next, unstarted episode
    episode: Episode | None = None
    up_next: bool = False


async def continue_watching(session: AsyncSession, limit: int = 24) -> list[ContinueEntry]:
    """Unfinished titles, newest first. A series whose latest episode was finished
    stays here with its next episode, until its last episode is done."""
    rows = await session.execute(
        select(MediaItem, PlaybackProgress)
        .join(PlaybackProgress, PlaybackProgress.media_item_id == MediaItem.id)
        .where(PlaybackProgress.profile_id == LOCAL_PROFILE_ID)
        .order_by(PlaybackProgress.updated_at.desc())
    )
    seen: set[str] = set()
    result: list[ContinueEntry] = []
    for item, progress in rows.all():
        if item.id in seen:
            continue
        seen.add(item.id)
        if progress.episode_id is None:
            if not progress.is_watched and progress.position_seconds > 0:
                result.append(ContinueEntry(item, progress))
        else:
            full = await get_item(session, item.id)
            episode = series.find(full, progress.episode_id)
            if episode is None:
                continue
            if not progress.is_watched and progress.position_seconds > 0:
                result.append(ContinueEntry(full, progress, episode))
            elif progress.is_watched and (following := series.next_after(full, episode.id)):
                result.append(ContinueEntry(full, None, following, up_next=True))
        if len(result) == limit:
            break
    return result


async def progress_for_item(session: AsyncSession, item_id: str) -> Sequence[PlaybackProgress]:
    rows = await session.scalars(
        select(PlaybackProgress).where(
            PlaybackProgress.profile_id == LOCAL_PROFILE_ID,
            PlaybackProgress.media_item_id == item_id,
        )
    )
    return rows.all()
