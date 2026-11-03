"""An in-memory stand-in for the provider APIs, driven through httpx.MockTransport."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
TMDB_KEY = "test-tmdb-key-value"


def tmdb_row(
    identifier: int,
    title: str,
    *,
    kind: str = "movie",
    year: int = 1999,
    genres: list[int] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": identifier,
        "media_type": kind,
        "overview": f"About {title}.",
        "poster_path": f"/poster{identifier}.jpg",
        "backdrop_path": f"/backdrop{identifier}.jpg",
        "genre_ids": genres if genres is not None else [18],
        "original_language": "en",
    }
    if kind == "movie":
        row |= {"title": title, "original_title": title, "release_date": f"{year}-03-31"}
    else:
        row |= {"name": title, "original_name": title, "first_air_date": f"{year}-01-01"}
    return row


class FakeUpstream:
    def __init__(self) -> None:
        self.online = True
        self.image_body = JPEG
        self.route: Callable[[httpx.Request], httpx.Response] | None = None
        self.requests: list[httpx.Request] = []
        self.tmdb_search: list[dict[str, Any]] = [
            tmdb_row(603, "The Matrix"),
            tmdb_row(100, "Cosmos", kind="tv", year=1980, genres=[99]),
            tmdb_row(200, "Blue Planet Movie", year=2001, genres=[99]),
        ]
        self.tvmaze_search: list[dict[str, Any]] = [
            {"score": 1, "show": self.tvmaze_show(82, "Slow Horses", 2022)}
        ]

    @staticmethod
    def tvmaze_show(identifier: int, name: str, year: int) -> dict[str, Any]:
        return {
            "id": identifier,
            "name": name,
            "type": "Scripted",
            "language": "English",
            "genres": ["Drama", "Thriller"],
            "premiered": f"{year}-04-01",
            "averageRuntime": 45,
            "rating": {"average": 8.1},
            "summary": "<p>Spies <b>in</b> trouble &amp; disgrace.</p><script>alert(1)</script>",
            "image": {
                "medium": f"https://static.tvmaze.com/uploads/images/medium_portrait/1/{identifier}.jpg"
            },
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.route is not None and request.url.host == "archive.org":
            return self.route(request)
        if not self.online:
            raise httpx.ConnectError("offline", request=request)
        host, path = request.url.host, request.url.path
        if host in {"image.tmdb.org", "static.tvmaze.com"}:
            return httpx.Response(
                200, content=self.image_body, headers={"content-type": "image/jpeg"}
            )
        if host == "api.tmdb.org":
            return self._tmdb(path)
        if host == "api.tvmaze.com":
            return self._tvmaze(path)
        return httpx.Response(599)

    def _tmdb(self, path: str) -> httpx.Response:
        path = path.removeprefix("/3")
        if path == "/search/multi":
            return httpx.Response(200, json={"results": self.tmdb_search})
        if path.startswith("/genre/"):
            return httpx.Response(
                200,
                json={"genres": [{"id": 18, "name": "Drama"}, {"id": 99, "name": "Documentary"}]},
            )
        if path == "/movie/603":
            return httpx.Response(200, json=self._movie(603, "The Matrix", 18, "Drama"))
        if path == "/movie/604":
            return httpx.Response(200, json=self._movie(604, "The Matrix Reloaded", 18, "Drama"))
        if path == "/movie/200":
            return httpx.Response(
                200, json=self._movie(200, "Blue Planet Movie", 99, "Documentary")
            )
        if path == "/tv/100":
            return httpx.Response(
                200,
                json={
                    "id": 100,
                    "name": "Cosmos",
                    "first_air_date": "1980-09-28",
                    "episode_run_time": [60],
                    "genres": [{"id": 99, "name": "Documentary"}],
                    "seasons": [{"season_number": 2}, {"season_number": 1}],
                    "original_language": "en",
                    "vote_average": 8.8,
                    "credits": {"cast": [{"name": "Carl Sagan", "character": "Host"}], "crew": []},
                    "content_ratings": {"results": [{"iso_3166_1": "US", "rating": "TV-PG"}]},
                    "poster_path": "/poster100.jpg",
                    "backdrop_path": "/backdrop100.jpg",
                },
            )
        if path.startswith("/tv/100/season/"):
            number = int(path.rsplit("/", 1)[1])
            return httpx.Response(
                200,
                json={
                    "id": 1000 + number,
                    "name": f"Season {number}",
                    "episodes": [
                        {"id": 3, "episode_number": 2, "name": "Second", "still_path": "/s2.jpg"},
                        {"id": 2, "episode_number": 1, "name": "First", "runtime": 58},
                    ],
                },
            )
        return httpx.Response(404, json={})

    @staticmethod
    def _movie(identifier: int, title: str, genre_id: int, genre: str) -> dict[str, Any]:
        return {
            "id": identifier,
            "title": title,
            "original_title": title,
            "overview": f"About {title}.",
            "release_date": "1999-03-31",
            "runtime": 136,
            "genres": [{"id": genre_id, "name": genre}],
            "original_language": "en",
            "spoken_languages": [{"iso_639_1": "en"}, {"iso_639_1": "fr"}],
            "vote_average": 8.2,
            "poster_path": f"/poster{identifier}.jpg",
            "backdrop_path": f"/backdrop{identifier}.jpg",
            "credits": {
                "cast": [{"name": "Keanu Reeves", "character": "Neo"}],
                "crew": [{"name": "Lana Wachowski", "job": "Director"}],
            },
            "release_dates": {
                "results": [{"iso_3166_1": "US", "release_dates": [{"certification": "R"}]}]
            },
        }

    def _tvmaze(self, path: str) -> httpx.Response:
        if path == "/search/shows":
            return httpx.Response(200, json=self.tvmaze_search)
        if path == "/shows/82":
            show = self.tvmaze_show(82, "Slow Horses", 2022)
            show["_embedded"] = {
                "seasons": [{"id": 1, "number": 1, "name": "", "premiereDate": "2022-04-01"}],
                "episodes": [
                    {"id": 12, "season": 1, "number": 2, "name": "Two", "runtime": 45},
                    {"id": 11, "season": 1, "number": 1, "name": "One", "summary": "<p>Start</p>"},
                    {"id": 13, "season": 1, "number": None, "name": "Special"},
                ],
                "cast": [
                    {"person": {"name": "Gary Oldman"}, "character": {"name": "Jackson Lamb"}}
                ],
                "crew": [
                    {"type": "Creator", "person": {"name": "Will Smith"}},
                    {"type": "Grip", "person": {"name": "Nobody"}},
                ],
                "images": [
                    {
                        "type": "background",
                        "main": True,
                        "resolutions": {
                            "original": {
                                "url": "https://static.tvmaze.com/uploads/images/original_untouched/2/82.jpg"
                            }
                        },
                    }
                ],
            }
            return httpx.Response(200, json=show)
        return httpx.Response(404, json={})
