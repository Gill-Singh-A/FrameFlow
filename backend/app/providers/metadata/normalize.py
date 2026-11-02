"""Defensive conversions for provider payload fields."""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Any

_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")
MAX_TEXT = 5000

LANGUAGE_CODES = {
    "arabic": "ar",
    "bengali": "bn",
    "chinese": "zh",
    "czech": "cs",
    "danish": "da",
    "dutch": "nl",
    "english": "en",
    "finnish": "fi",
    "french": "fr",
    "german": "de",
    "greek": "el",
    "hebrew": "he",
    "hindi": "hi",
    "hungarian": "hu",
    "indonesian": "id",
    "italian": "it",
    "japanese": "ja",
    "korean": "ko",
    "malay": "ms",
    "marathi": "mr",
    "norwegian": "no",
    "polish": "pl",
    "portuguese": "pt",
    "punjabi": "pa",
    "romanian": "ro",
    "russian": "ru",
    "spanish": "es",
    "swedish": "sv",
    "tamil": "ta",
    "telugu": "te",
    "thai": "th",
    "turkish": "tr",
    "ukrainian": "uk",
    "urdu": "ur",
    "vietnamese": "vi",
}

GENRE_ALIASES = {"Science-Fiction": "Science Fiction", "Sci-Fi & Fantasy": "Science Fiction"}


def clean_text(value: Any) -> str | None:
    """Plain text from a provider field. Markup is removed, never interpreted."""
    if not isinstance(value, str):
        return None
    text = html.unescape(_TAG.sub(" ", value))
    text = _SPACE.sub(" ", _TAG.sub(" ", text)).strip()
    return text[:MAX_TEXT] or None


def parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def int_or_none(value: Any, *, minimum: int = 0, maximum: int = 10_000_000) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = int(value)
    return number if minimum <= number <= maximum else None


def rating_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return round(float(value), 1) if value <= 10 else None


def language_code(name: Any) -> str | None:
    if not isinstance(name, str) or not name:
        return None
    lowered = name.strip().lower()
    if len(lowered) == 2 and lowered.isalpha():
        return lowered
    return LANGUAGE_CODES.get(lowered)


def genre_name(name: str) -> str:
    """One spelling per genre across providers, so that filters match both."""
    return GENRE_ALIASES.get(name, name)


CREW_ORDER = ("Director", "Creator", "Developer", "Writer", "Screenplay", "Executive Producer")


def crew_rank(job: str | None) -> int:
    """Sort key that lists the most identifying credits first."""
    return CREW_ORDER.index(job) if job in CREW_ORDER else len(CREW_ORDER)


def str_list(value: Any, *, limit: int = 30) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(cleaned for item in value[:limit] if (cleaned := clean_text(item)))
