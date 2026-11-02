"""Title normalization and metadata match scoring. Pure functions, no I/O."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.domain.enums import MediaType

AUTO_ACCEPT_CONFIDENCE = 0.9

_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE = re.compile(r"\s+")
_LEADING_ARTICLE = re.compile(r"^(the|a|an)\s+")


def fold(text: str) -> str:
    """Lower-cased, accent-free text, for storage in `search_text` and for comparison."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _SPACE.sub(" ", stripped.casefold()).strip()


def normalize_title(title: str) -> str:
    folded = fold(title).replace("&", " and ")
    folded = _NON_WORD.sub(" ", folded).replace("_", " ")
    return _LEADING_ARTICLE.sub("", _SPACE.sub(" ", folded).strip())


@dataclass(frozen=True, slots=True)
class MatchQuery:
    title: str
    year: int | None = None
    media_type: MediaType | None = None


def score_match(
    query: MatchQuery, title: str, year: int | None, media_type: MediaType | None
) -> float:
    """A confidence in [0, 1]: mostly title, adjusted by year and content type."""
    similarity = SequenceMatcher(None, normalize_title(query.title), normalize_title(title)).ratio()
    score = similarity * 0.75

    if query.year is None or year is None:
        score += 0.10
    else:
        gap = abs(query.year - year)
        score += 0.20 if gap == 0 else 0.10 if gap == 1 else -0.15

    if query.media_type is None or media_type is None or query.media_type == MediaType.UNKNOWN:
        score += 0.025
    elif query.media_type == media_type:
        score += 0.05
    else:
        score -= 0.10
    return round(min(max(score, 0.0), 1.0), 3)


def is_auto_accept(confidence: float) -> bool:
    return confidence >= AUTO_ACCEPT_CONFIDENCE
