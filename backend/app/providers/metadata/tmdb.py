"""TMDB adapter (API v3). Requires a free key; see README for attribution rules."""

from __future__ import annotations

import asyncio
import re
from statistics import median
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.enums import MediaType
from app.providers.metadata.base import (
    Candidate,
    Credit,
    Details,
    EpisodeData,
    SeasonData,
)
from app.providers.metadata.normalize import (
    clean_text,
    crew_rank,
    genre_name,
    int_or_none,
    language_code,
    parse_date,
    rating_or_none,
)
from app.providers.resilient import ProviderError, ProviderNotFoundError, ResilientClient

DOCUMENTARY_GENRE_ID = 99
_EXTERNAL_ID = re.compile(r"^(movie|tv)/([1-9]\d{0,9})$")
_IMAGE_REF = re.compile(
    r"^(w92|w154|w185|w300|w342|w500|w780|w1280|original)/[A-Za-z0-9_-]{1,64}\.(jpg|jpeg|png|webp)$"
)
_IMAGE_PATH = re.compile(r"^/[A-Za-z0-9_-]{1,64}\.(jpg|jpeg|png|webp)$")
MAX_CAST = 20
MAX_SEASON_FETCH_CONCURRENCY = 4
MAX_SEASONS = 60
CREW_JOBS = {"Director", "Writer", "Screenplay", "Creator", "Executive Producer"}


def _image(path: Any, size: str) -> str | None:
    return f"{size}{path}" if isinstance(path, str) and _IMAGE_PATH.match(path) else None


log = get_logger(__name__)
_TMDB_API_HOSTS = ("api.tmdb.org", "api.themoviedb.org")


def api_bases(configured: str) -> list[str]:
    """The configured API base first, then TMDB's other official API hostname. A custom
    base (a mirror or a test stub) gets no alternate."""
    base = configured.rstrip("/")
    parts = base.split("/")
    if len(parts) < 3 or parts[0] != "https:" or parts[2] not in _TMDB_API_HOSTS:
        return [base]
    other = next(h for h in _TMDB_API_HOSTS if h != parts[2])
    return [base, "/".join([*parts[:2], other, *parts[3:]])]


class TmdbProvider:
    provider_id = "tmdb"
    display_name = "TMDB"
    attribution = "This product uses the TMDB API but is not endorsed or certified by TMDB."

    def __init__(self, settings: Settings, http: ResilientClient) -> None:
        self._key = settings.tmdb_api_key.get_secret_value() if settings.tmdb_api_key else ""
        self._bases = api_bases(settings.tmdb_api_base_url)
        self._base = self._bases[0]
        self._image_base = settings.tmdb_image_base_url.rstrip("/")
        self._http = http
        self._genres: dict[str, dict[int, str]] = {}

    @property
    def configured(self) -> bool:
        return bool(self._key)

    @property
    def supported_types(self) -> frozenset[MediaType]:
        return frozenset({MediaType.MOVIE, MediaType.SERIES, MediaType.DOCUMENTARY})

    def image_url(self, ref: str) -> str | None:
        return f"{self._image_base}/{ref}" if _IMAGE_REF.match(ref) else None

    def is_valid_external_id(self, external_id: str) -> bool:
        return _EXTERNAL_ID.match(external_id) is not None

    async def _get(self, path: str, **params: Any) -> Any:
        if not self.configured:
            raise ProviderError(self.provider_id, "not_configured", "TMDB has no API key.")
        headers: dict[str, str] = {}
        if self._key.startswith("eyJ"):  # v4 read access token
            headers["Authorization"] = f"Bearer {self._key}"
        else:
            params["api_key"] = self._key
        try:
            return await self._http.get_json(f"{self._base}{path}", params=params, headers=headers)
        except ProviderError as exc:
            # TMDB answers on two API hostnames, and some networks block only one.
            alternates = [b for b in self._bases if b != self._base]
            if exc.kind not in {"unavailable", "timeout"} or not alternates:
                raise
            payload = await self._http.get_json(
                f"{alternates[0]}{path}", params=params, headers=headers
            )
            log.info("tmdb_host_switched", host=alternates[0].split("/")[2])
            self._base = alternates[0]
            return payload

    @property
    def api_host(self) -> str:
        return self._base.split("/")[2]

    async def _genre_map(self, kind: str) -> dict[int, str]:
        if kind not in self._genres:
            payload = await self._get(f"/genre/{kind}/list")
            self._genres[kind] = {
                g["id"]: g["name"]
                for g in payload.get("genres", [])
                if isinstance(g.get("id"), int) and isinstance(g.get("name"), str)
            }
        return self._genres[kind]

    async def search(self, query: str) -> list[Candidate]:
        # search/multi also matches people, which delivers search-by-person.
        payload = await self._get("/search/multi", query=query, include_adult="false")
        movie_genres, tv_genres = await asyncio.gather(
            self._genre_map("movie"), self._genre_map("tv")
        )
        results: list[Candidate] = []
        seen: set[str] = set()
        for entry in payload.get("results", []):
            if not isinstance(entry, dict):
                continue
            rows = entry.get("known_for", []) if entry.get("media_type") == "person" else [entry]
            for row in rows:
                candidate = self._candidate(row, movie_genres, tv_genres)
                if candidate and candidate.external_id not in seen:
                    seen.add(candidate.external_id)
                    results.append(candidate)
        return results

    def _candidate(
        self, row: Any, movie_genres: dict[int, str], tv_genres: dict[int, str]
    ) -> Candidate | None:
        if not isinstance(row, dict):
            return None
        kind, external = row.get("media_type"), int_or_none(row.get("id"), minimum=1)
        if kind not in {"movie", "tv"} or external is None or row.get("adult"):
            return None
        title = clean_text(row.get("title") or row.get("name"))
        if not title:
            return None
        genre_ids = [g for g in row.get("genre_ids") or [] if isinstance(g, int)]
        names = movie_genres if kind == "movie" else tv_genres
        documentary = DOCUMENTARY_GENRE_ID in genre_ids
        released = parse_date(row.get("release_date") or row.get("first_air_date"))
        return Candidate(
            provider=self.provider_id,
            external_id=f"{kind}/{external}",
            media_type=_media_type(kind, documentary),
            is_documentary=documentary,
            title=title,
            original_title=clean_text(row.get("original_title") or row.get("original_name")),
            overview=clean_text(row.get("overview")),
            year=released.year if released else None,
            language=language_code(row.get("original_language")),
            genres=tuple(genre_name(names[g]) for g in genre_ids if g in names),
            poster_ref=_image(row.get("poster_path"), "w500"),
            backdrop_ref=_image(row.get("backdrop_path"), "w1280"),
        )

    async def get_details(self, external_id: str) -> Details:
        match = _EXTERNAL_ID.match(external_id)
        if match is None:
            raise ProviderNotFoundError(self.provider_id)
        kind, numeric = match.group(1), match.group(2)
        if kind == "movie":
            payload = await self._get(
                f"/movie/{numeric}", append_to_response="credits,release_dates"
            )
            return self._movie(external_id, payload)
        payload = await self._get(f"/tv/{numeric}", append_to_response="credits,content_ratings")
        seasons = await self._seasons(numeric, payload)
        return self._series(external_id, payload, seasons)

    async def _seasons(self, numeric: str, show: dict[str, Any]) -> tuple[SeasonData, ...]:
        numbers = [
            n
            for s in show.get("seasons") or []
            if isinstance(s, dict) and (n := int_or_none(s.get("season_number"))) is not None
        ][:MAX_SEASONS]
        gate = asyncio.Semaphore(MAX_SEASON_FETCH_CONCURRENCY)

        async def fetch(number: int) -> SeasonData:
            async with gate:
                payload = await self._get(f"/tv/{numeric}/season/{number}")
            return _season(number, payload)

        return tuple(await asyncio.gather(*(fetch(n) for n in numbers)))

    def _movie(self, external_id: str, p: dict[str, Any]) -> Details:
        genres, documentary = _genres(p)
        released = parse_date(p.get("release_date"))
        runtime = int_or_none(p.get("runtime"), minimum=1, maximum=2000)
        return Details(
            provider=self.provider_id,
            external_id=external_id,
            media_type=MediaType.DOCUMENTARY if documentary else MediaType.MOVIE,
            is_documentary=documentary,
            title=clean_text(p.get("title")) or "Untitled",
            original_title=clean_text(p.get("original_title")),
            overview=clean_text(p.get("overview")),
            release_date=released,
            year=released.year if released else None,
            runtime_seconds=runtime * 60 if runtime else None,
            genres=genres,
            languages=_languages(p),
            credits=_credits(p.get("credits")),
            poster_ref=_image(p.get("poster_path"), "w500"),
            backdrop_ref=_image(p.get("backdrop_path"), "w1280"),
            age_rating=_movie_certification(p),
            rating=rating_or_none(p.get("vote_average")),
            rating_source="TMDB user score",
            attribution=self.attribution,
        )

    def _series(
        self, external_id: str, p: dict[str, Any], seasons: tuple[SeasonData, ...]
    ) -> Details:
        genres, documentary = _genres(p)
        released = parse_date(p.get("first_air_date"))
        return Details(
            provider=self.provider_id,
            external_id=external_id,
            media_type=MediaType.SERIES,
            is_documentary=documentary,
            title=clean_text(p.get("name")) or "Untitled",
            original_title=clean_text(p.get("original_name")),
            overview=clean_text(p.get("overview")),
            release_date=released,
            year=released.year if released else None,
            runtime_seconds=_series_runtime(p, seasons),
            genres=genres,
            languages=_languages(p),
            credits=_credits(p.get("credits"), _creators(p)),
            seasons=seasons,
            poster_ref=_image(p.get("poster_path"), "w500"),
            backdrop_ref=_image(p.get("backdrop_path"), "w1280"),
            age_rating=_series_certification(p),
            rating=rating_or_none(p.get("vote_average")),
            rating_source="TMDB user score",
            attribution=self.attribution,
        )


def _media_type(kind: str, documentary: bool) -> MediaType:
    if kind == "tv":
        return MediaType.SERIES
    return MediaType.DOCUMENTARY if documentary else MediaType.MOVIE


def _genres(p: dict[str, Any]) -> tuple[tuple[str, ...], bool]:
    rows = [g for g in p.get("genres") or [] if isinstance(g, dict)]
    names = tuple(genre_name(n) for g in rows if (n := clean_text(g.get("name"))))
    return names, any(g.get("id") == DOCUMENTARY_GENRE_ID for g in rows)


def _languages(p: dict[str, Any]) -> tuple[str, ...]:
    primary = language_code(p.get("original_language"))
    spoken = [
        code
        for row in p.get("spoken_languages") or []
        if isinstance(row, dict) and (code := language_code(row.get("iso_639_1")))
    ]
    return tuple(dict.fromkeys([*([primary] if primary else []), *spoken]))


def _series_runtime(p: dict[str, Any], seasons: tuple[SeasonData, ...]) -> int | None:
    """Typical episode length. TMDB often leaves `episode_run_time` empty."""
    for value in p.get("episode_run_time") or []:
        minutes = int_or_none(value, minimum=1, maximum=2000)
        if minutes:
            return minutes * 60
    known = [e.runtime_seconds for s in seasons if s.number > 0 for e in s.episodes]
    runtimes = [seconds for seconds in known if seconds]
    return int(median(runtimes)) if runtimes else None


def _creators(p: dict[str, Any]) -> tuple[Credit, ...]:
    return tuple(
        Credit(name=name, role="crew", job="Creator")
        for row in p.get("created_by") or []
        if isinstance(row, dict) and (name := clean_text(row.get("name")))
    )


def _credits(block: Any, creators: tuple[Credit, ...] = ()) -> tuple[Credit, ...]:
    if not isinstance(block, dict):
        return creators
    cast = [
        Credit(name=name, role="cast", character=clean_text(c.get("character")))
        for c in (block.get("cast") or [])[:MAX_CAST]
        if isinstance(c, dict) and (name := clean_text(c.get("name")))
    ]
    listed = [
        Credit(name=name, role="crew", job=c["job"])
        for c in block.get("crew") or []
        if isinstance(c, dict) and c.get("job") in CREW_JOBS and (name := clean_text(c.get("name")))
    ]
    crew = sorted(dict.fromkeys((*creators, *listed)), key=lambda c: crew_rank(c.job))
    return (*cast, *crew)


def _season(number: int, p: Any) -> SeasonData:
    if not isinstance(p, dict):
        return SeasonData(number=number)
    episodes: dict[int, EpisodeData] = {}
    for row in p.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        episode = int_or_none(row.get("episode_number"))
        if episode is None:
            continue
        runtime = int_or_none(row.get("runtime"), minimum=1, maximum=2000)
        episodes[episode] = EpisodeData(
            number=episode,
            title=clean_text(row.get("name")),
            overview=clean_text(row.get("overview")),
            air_date=parse_date(row.get("air_date")),
            runtime_seconds=runtime * 60 if runtime else None,
            still_ref=_image(row.get("still_path"), "w300"),
            external_id=str(row["id"]) if isinstance(row.get("id"), int) else None,
        )
    return SeasonData(
        number=number,
        title=clean_text(p.get("name")),
        overview=clean_text(p.get("overview")),
        air_date=parse_date(p.get("air_date")),
        poster_ref=_image(p.get("poster_path"), "w500"),
        external_id=str(p["id"]) if isinstance(p.get("id"), int) else None,
        episodes=tuple(episodes[n] for n in sorted(episodes)),
    )


def _movie_certification(p: dict[str, Any]) -> str | None:
    block = p.get("release_dates")
    for country in (block or {}).get("results") or [] if isinstance(block, dict) else []:
        if isinstance(country, dict) and country.get("iso_3166_1") == "US":
            for release in country.get("release_dates") or []:
                if isinstance(release, dict) and (cert := clean_text(release.get("certification"))):
                    return cert[:32]
    return None


def _series_certification(p: dict[str, Any]) -> str | None:
    block = p.get("content_ratings")
    for row in (block or {}).get("results") or [] if isinstance(block, dict) else []:
        if (
            isinstance(row, dict)
            and row.get("iso_3166_1") == "US"
            and (rating := clean_text(row.get("rating")))
        ):
            return rating[:32]
    return None
