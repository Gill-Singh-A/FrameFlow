"""Watch progress persistence and the watched threshold."""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LOCAL_PROFILE_ID, PlaybackProgress, new_id, utcnow


def reached_watched(position: float, duration: float | None, threshold: float) -> bool:
    return bool(duration) and duration > 0 and position / duration >= threshold  # type: ignore[operator]


async def find_progress(
    session: AsyncSession, media_id: str, episode_id: str | None
) -> PlaybackProgress | None:
    statement = select(PlaybackProgress).where(
        PlaybackProgress.profile_id == LOCAL_PROFILE_ID,
        PlaybackProgress.media_item_id == media_id,
    )
    if episode_id is None:
        statement = statement.where(PlaybackProgress.episode_id.is_(None))
    else:
        statement = statement.where(PlaybackProgress.episode_id == episode_id)
    return await session.scalar(statement.execution_options(populate_existing=True))


async def record_progress(
    session: AsyncSession,
    *,
    media_id: str,
    episode_id: str | None,
    position: float,
    duration: float | None,
    threshold: float,
) -> PlaybackProgress:
    """Saves a position atomically. Watched becomes true at the threshold, never false here.

    Progress reports can arrive together (a pause and a page close), so this is one
    upsert against the matching partial unique index, not a read followed by a write.
    """
    position = max(position, 0.0)
    duration = duration if duration and duration > 0 else None
    statement = insert(PlaybackProgress).values(
        id=new_id(),
        profile_id=LOCAL_PROFILE_ID,
        media_item_id=media_id,
        episode_id=episode_id,
        position_seconds=position,
        duration_seconds=duration,
        is_watched=reached_watched(position, duration, threshold),
        updated_at=utcnow(),
    )
    excluded = statement.excluded
    kept_duration = func.coalesce(excluded.duration_seconds, PlaybackProgress.duration_seconds)
    watched_now = case(
        (kept_duration > 0, excluded.position_seconds / kept_duration >= threshold),
        else_=False,
    )
    keys = ["profile_id", "episode_id"] if episode_id else ["profile_id", "media_item_id"]
    where = (
        PlaybackProgress.episode_id.is_not(None)
        if episode_id
        else PlaybackProgress.episode_id.is_(None)
    )
    statement = statement.on_conflict_do_update(
        index_elements=keys,
        index_where=where,
        set_={
            "position_seconds": excluded.position_seconds,
            "duration_seconds": kept_duration,
            "is_watched": PlaybackProgress.is_watched | watched_now,
            "updated_at": excluded.updated_at,
        },
    )
    await session.execute(statement)
    await session.commit()
    row = await find_progress(session, media_id, episode_id)
    assert row is not None
    return row


async def resume_position(
    session: AsyncSession, media_id: str, episode_id: str | None
) -> float | None:
    row = await find_progress(session, media_id, episode_id)
    if row is None or row.is_watched or row.position_seconds < 5:
        return None
    return row.position_seconds
