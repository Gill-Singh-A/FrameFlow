"""Episode order and what to watch next. Order comes from metadata, never file order."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.db.models import Episode, MediaItem, PlaybackProgress

RESUME_AFTER_SECONDS = 5.0


def ordered_episodes(item: MediaItem) -> list[Episode]:
    """Numbered seasons in order, then episodes in order. Specials (season 0) are left
    out: their place in a viewing order is not knowable from the numbers alone."""
    seasons = sorted(
        (s for s in item.seasons if s.season_number > 0), key=lambda s: s.season_number
    )
    return [e for s in seasons for e in sorted(s.episodes, key=lambda e: e.episode_number)]


def find(item: MediaItem, episode_id: str) -> Episode | None:
    return next((e for s in item.seasons for e in s.episodes if e.id == episode_id), None)


def episode_label(episode: Episode) -> str:
    return f"S{episode.season.season_number} E{episode.episode_number}"


def next_after(item: MediaItem, episode_id: str) -> Episode | None:
    episodes = ordered_episodes(item)
    for position, episode in enumerate(episodes):
        if episode.id == episode_id:
            return episodes[position + 1] if position + 1 < len(episodes) else None
    return None


@dataclass(frozen=True, slots=True)
class UpNext:
    episode: Episode
    resume: bool
    position_seconds: float


def up_next(item: MediaItem, progress: Iterable[PlaybackProgress]) -> UpNext | None:
    """The episode to resume, or the one after the last one finished.

    The most recently touched episode decides: unfinished means resume it, finished
    means the next one. With no progress at all it is the first episode, and once the
    last episode is finished there is nothing up next.
    """
    episodes = ordered_episodes(item)
    if not episodes:
        return None
    known = {e.id for e in episodes}
    rows: Sequence[PlaybackProgress] = sorted(
        (p for p in progress if p.episode_id in known), key=lambda p: p.updated_at, reverse=True
    )
    if not rows:
        return UpNext(episodes[0], False, 0.0)
    latest = rows[0]
    assert latest.episode_id is not None
    if not latest.is_watched and latest.position_seconds >= RESUME_AFTER_SECONDS:
        current = next(e for e in episodes if e.id == latest.episode_id)
        return UpNext(current, True, latest.position_seconds)
    if not latest.is_watched:
        current = next(e for e in episodes if e.id == latest.episode_id)
        return UpNext(current, False, 0.0)
    following = next_after(item, latest.episode_id)
    return UpNext(following, False, 0.0) if following else None
