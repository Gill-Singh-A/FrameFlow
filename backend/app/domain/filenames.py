"""Release-style name parsing. Pure and best-effort: a guess that matching then verifies."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

_EXTENSION = re.compile(r"\.[A-Za-z0-9]{2,4}$")
_BRACKETED = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_SEASON_EPISODE = re.compile(r"\b[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})\b")
_CROSS_EPISODE = re.compile(r"\b(\d{1,2})x(\d{2,3})\b")
_SEASON_WORD = re.compile(r"\b(?:season|series)[ ._-]*(\d{1,2})\b", re.I)
_EPISODE_WORD = re.compile(r"\b(?:episode|ep|e)[ ._-]*(\d{1,3})\b", re.I)
_DASH_NUMBER = re.compile(r"\s-\s(\d{2,3})(?:\s|$)")
_YEAR = re.compile(r"(?<![\d])(19\d{2}|20\d{2})(?![\d])")
_QUALITY = re.compile(
    r"\b(2160p|1440p|1080[pi]|720p|576p|480p|4k|uhd|hdr|bluray|blu-ray|bdrip|brrip|web-?dl|"
    r"webrip|web|hdtv|dvdrip|dvd|remux|x264|x265|h\.?264|h\.?265|hevc|av1|xvid|aac|ac3|dts|"
    r"proper|repack|extended|unrated|remastered)\b",
    re.I,
)
_GROUP = re.compile(r"-([A-Za-z0-9]{2,16})$")
_SEPARATORS = re.compile(r"[._]+")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class ParsedName:
    title: str | None = None
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    release_group: str | None = None


def _spaced(text: str) -> str:
    # Dots inside codec names survive, so strip them only after finding quality tokens.
    return _SPACE.sub(" ", _SEPARATORS.sub(" ", text)).strip(" -_()")


def _parse_component(raw: str) -> ParsedName:
    stem = _EXTENSION.sub("", raw)
    group_match = _GROUP.search(stem)
    has_markers = _QUALITY.search(stem) is not None or _SEASON_EPISODE.search(stem) is not None
    group = group_match.group(1) if group_match and has_markers else None
    text = _BRACKETED.sub(" ", stem)
    text = _SEPARATORS.sub(" ", text)
    text = _SPACE.sub(" ", text).strip()

    season = episode = None
    cuts: list[int] = []
    for pattern in (_SEASON_EPISODE, _CROSS_EPISODE):
        if match := pattern.search(text):
            season, episode = int(match[1]), int(match[2])
            cuts.append(match.start())
            break
    if season is None and (match := _SEASON_WORD.search(text)):
        season = int(match[1])
        cuts.append(match.start())
    if episode is None and (match := _EPISODE_WORD.search(text)):
        episode = int(match[1])
        cuts.append(match.start())
    if episode is None and (match := _DASH_NUMBER.search(text)):
        episode = int(match[1])
        cuts.append(match.start())

    # A title can be a year ("1917"), so the year must follow some title text.
    year = None
    for match in _YEAR.finditer(text):
        if match.start() > 0:
            year = int(match[1])
            cuts.append(match.start())
            break
    if match := _QUALITY.search(text):
        cuts.append(match.start())

    title = _spaced(text[: min(cuts)] if cuts else text)
    return ParsedName(title or None, year, season, episode, group)


def parse_release_path(path: str) -> ParsedName:
    """Parses a manifest path, using parent folders for what the file name lacks."""
    parts = PurePosixPath(path).parts
    parsed = _parse_component(parts[-1]) if parts else ParsedName()
    title, year, season, episode, group = (
        parsed.title,
        parsed.year,
        parsed.season,
        parsed.episode,
        parsed.release_group,
    )
    for folder in reversed(parts[:-1]):
        parent = _parse_component(folder)
        season = season if season is not None else parent.season
        year = year or parent.year
        group = group or parent.release_group
        # "E03.mkv" or "Season 1/Pilot.mkv" keep the show's name in a folder.
        weak_title = title is None or (parsed.episode is not None and not parsed.title)
        folder_is_show = parsed.season is None and parent.season is not None
        if parent.title and (weak_title or folder_is_show):
            title = parent.title
    return ParsedName(title, year, season, episode, group)
