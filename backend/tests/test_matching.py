from __future__ import annotations

import pytest

from app.domain.enums import MediaType
from app.domain.matching import MatchQuery, fold, is_auto_accept, normalize_title, score_match


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("The Matrix", "matrix"),
        ("Amélie", "amelie"),
        ("Law & Order: SVU", "law and order svu"),
        ("  A   Quiet_Place! ", "quiet place"),
    ],
)
def test_normalize_title(raw: str, expected: str) -> None:
    assert normalize_title(raw) == expected


def test_fold_keeps_words() -> None:
    assert fold("Pokémon  GO") == "pokemon go"


def test_exact_match_with_year_and_type_is_auto_accepted() -> None:
    query = MatchQuery("The Matrix", 1999, MediaType.MOVIE)
    assert is_auto_accept(score_match(query, "Matrix, The", 1999, MediaType.MOVIE)) is False
    assert is_auto_accept(score_match(query, "The Matrix", 1999, MediaType.MOVIE)) is True


def test_wrong_year_blocks_auto_accept() -> None:
    query = MatchQuery("Dune", 2021, MediaType.MOVIE)
    assert is_auto_accept(score_match(query, "Dune", 1984, MediaType.MOVIE)) is False


def test_wrong_type_blocks_auto_accept() -> None:
    query = MatchQuery("Dune", 2000, MediaType.MOVIE)
    assert is_auto_accept(score_match(query, "Dune", 2000, MediaType.SERIES)) is False


def test_missing_year_alone_is_not_enough() -> None:
    assert is_auto_accept(score_match(MatchQuery("Dune"), "Dune", 2021, None)) is False


def test_better_title_scores_higher() -> None:
    query = MatchQuery("The Matrix", 1999)
    assert score_match(query, "The Matrix", 1999, None) > score_match(
        query, "The Matrix Reloaded", 1999, None
    )
