from __future__ import annotations

import pytest

from app.domain.filenames import parse_release_path


@pytest.mark.parametrize(
    ("path", "title", "year", "season", "episode"),
    [
        (
            "Night.of.the.Living.Dead.1968.1080p.BluRay.x264-GROUP.mkv",
            "Night of the Living Dead",
            1968,
            None,
            None,
        ),
        ("Sherlock Jr (1924).mp4", "Sherlock Jr", 1924, None, None),
        ("1917.2019.1080p.mkv", "1917", 2019, None, None),
        ("Show.Name.S01E02.Episode.Title.720p.mkv", "Show Name", None, 1, 2),
        ("Show Name - 2x05 - Title.mkv", "Show Name", None, 2, 5),
        ("Show Name/Season 3/E07.mkv", "Show Name", None, 3, 7),
        ("Show Name (2019)/Season 02/Show Name - S02E04.mkv", "Show Name", 2019, 2, 4),
        ("[Group] Some Show - 03 [1080p].mkv", "Some Show", None, None, 3),
        ("The Golfers/The Golfers.mp4", "The Golfers", None, None, None),
    ],
)
def test_parse_release_path(
    path: str, title: str, year: int | None, season: int | None, episode: int | None
) -> None:
    parsed = parse_release_path(path)
    assert (parsed.title, parsed.year, parsed.season, parsed.episode) == (
        title,
        year,
        season,
        episode,
    )


def test_release_group() -> None:
    assert parse_release_path("A.Film.2001.1080p.x264-GRP.mkv").release_group == "GRP"
    assert parse_release_path("Spider-Man.mkv").release_group is None


@pytest.mark.parametrize("path", ["", ".mkv", "---.mkv"])
def test_unparseable_names_do_not_raise(path: str) -> None:
    parse_release_path(path)
