"""Safe runtime preferences stored in the database."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppSetting

FEATURED_ENABLED = "featured_enabled"
# Seconds the Next Episode card counts down after an episode ends; 0 never auto-plays.
NEXT_EPISODE_COUNTDOWN = "next_episode_countdown_seconds"
AUTO_SOURCE_ENABLED = "auto_source_enabled"
# Overrides PLAYBACK_MAX_CACHE_GIB from Settings -> Storage; None keeps the configured one.
CACHE_LIMIT_GIB = "cache_limit_gib"
DEFAULTS: dict[str, object] = {
    FEATURED_ENABLED: True,
    NEXT_EPISODE_COUNTDOWN: 10,
    AUTO_SOURCE_ENABLED: None,
    CACHE_LIMIT_GIB: None,
}


async def get_preferences(session: AsyncSession) -> dict[str, object]:
    rows = await session.scalars(select(AppSetting))
    return {**DEFAULTS, **{row.key: row.value_json for row in rows}}


async def set_preference(session: AsyncSession, key: str, value: object) -> None:
    row = await session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value_json=value))
    else:
        row.value_json = value
    await session.commit()
