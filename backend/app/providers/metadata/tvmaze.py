"""TVmaze adapter. Keyless, series only, licensed CC BY-SA (attribution required)."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlsplit

from app.core.config import Settings
from app.domain.enums import MediaType
from app.providers.metadata.base import Candidate, Credit, Details, EpisodeData, SeasonData
from app.providers.metadata.normalize import (
    clean_text,
    crew_rank,
    genre_name,
    int_or_none,
    language_code,
    parse_date,
    rating_or_none,
    str_list,
)
from app.providers.resilient import ProviderNotFoundError, ResilientClient

_EXTERNAL_ID = re.compile(r"^[1-9]\d{0,9}$")
_IMAGE_REF = re.compile(r"^uploads/images/[a-z_]{1,32}/\d{1,6}/\d{1,12}\.(jpg|jpeg|png|webp)$")
MAX_CAST = 20


def _image_ref(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "static.tvmaze.com":
        return None
    ref = parts.path.lstrip("/")
    return ref if _IMAGE_REF.match(ref) else None


def _poster(block: Any) -> str | None:
    return _image_ref(block.get("medium")) if isinstance(block, dict) else None


def _is_documentary(show: dict[str, Any], genres: tuple[str, ...]) -> bool:
    return show.get("type") == "Documentary" or "Documentary" in genres


class TvmazeProvider:
    provider_id = "tvmaze"
    display_name = "TVmaze"
    attribution = "TV data from TVmaze (tvmaze.com), licensed CC BY-SA 4.0."

    def __init__(self, settings: Settings, http: ResilientClient) -> None:
        self._enabled = settings.tvmaze_enabled
        self._base = settings.tvmaze_api_base_url.rstrip("/")
        self._image_base = settings.tvmaze_image_base_url.rstrip("/")
        self._http = http

    @property
    def configured(self) -> bool:
        return self._enabled

    @property
    def supported_types(self) -> frozenset[MediaType]:
        return frozenset({MediaType.SERIES})

    def image_url(self, ref: str) -> str | None:
        return f"{self._image_base}/{ref}" if _IMAGE_REF.match(ref) else None

    def is_valid_external_id(self, external_id: str) -> bool:
        return _EXTERNAL_ID.match(external_id) is not None

    async def search(self, query: str) -> list[Candidate]:
        payload = await self._http.get_json(f"{self._base}/search/shows", params={"q": query})
        rows = payload if isinstance(payload, list) else []
        results = []
        for row in rows:
            candidate = self._candidate(row.get("show") if isinstance(row, dict) else None)
            if candidate:
                results.append(candidate)
        return results

    def _candidate(self, show: Any) -> Candidate | None:
        if not isinstance(show, dict):
            return None
        identifier = int_or_none(show.get("id"), minimum=1)
        title = clean_text(show.get("name"))
        if identifier is None or not title:
            return None
        genres = tuple(genre_name(g) for g in str_list(show.get("genres")))
        premiered = parse_date(show.get("premiered"))
        return Candidate(
            provider=self.provider_id,
            external_id=str(identifier),
            media_type=MediaType.SERIES,
            is_documentary=_is_documentary(show, genres),
            title=title,
            overview=clean_text(show.get("summary")),
            year=premiered.year if premiered else None,
            language=language_code(show.get("language")),
            genres=genres,
            poster_ref=_poster(show.get("image")),
        )

    async def get_details(self, external_id: str) -> Details:
        if not self.is_valid_external_id(external_id):
            raise ProviderNotFoundError(self.provider_id)
        show = await self._http.get_json(
            f"{self._base}/shows/{external_id}",
            params=[("embed[]", e) for e in ("seasons", "episodes", "cast", "crew", "images")],
        )
        if not isinstance(show, dict):
            raise ProviderNotFoundError(self.provider_id)
        raw_embedded = show.get("_embedded")
        embedded: dict[str, Any] = raw_embedded if isinstance(raw_embedded, dict) else {}
        genres = tuple(genre_name(g) for g in str_list(show.get("genres")))
        premiered = parse_date(show.get("premiered"))
        runtime = int_or_none(
            show.get("averageRuntime") or show.get("runtime"), minimum=1, maximum=2000
        )
        language = language_code(show.get("language"))
        rating_block = show.get("rating")
        rating = (
            rating_or_none(rating_block.get("average")) if isinstance(rating_block, dict) else None
        )
        return Details(
            provider=self.provider_id,
            external_id=external_id,
            media_type=MediaType.SERIES,
            is_documentary=_is_documentary(show, genres),
            title=clean_text(show.get("name")) or "Untitled",
            overview=clean_text(show.get("summary")),
            release_date=premiered,
            year=premiered.year if premiered else None,
            runtime_seconds=runtime * 60 if runtime else None,
            genres=genres,
            languages=(language,) if language else (),
            credits=_credits(embedded),
            seasons=_seasons(embedded),
            poster_ref=_poster(show.get("image")),
            backdrop_ref=_backdrop(embedded.get("images")),
            rating=rating,
            rating_source="TVmaze user rating" if rating is not None else None,
            attribution=self.attribution,
        )


def _credits(embedded: dict[str, Any]) -> tuple[Credit, ...]:
    cast = []
    for row in (embedded.get("cast") or [])[:MAX_CAST]:
        person = row.get("person") if isinstance(row, dict) else None
        name = clean_text(person.get("name")) if isinstance(person, dict) else None
        if name:
            character = row.get("character")
            label = clean_text(character.get("name")) if isinstance(character, dict) else None
            cast.append(Credit(name=name, role="cast", character=label))
    crew = []
    for row in embedded.get("crew") or []:
        person = row.get("person") if isinstance(row, dict) else None
        name = clean_text(person.get("name")) if isinstance(person, dict) else None
        job = clean_text(row.get("type")) if isinstance(row, dict) else None
        if name and job in {"Creator", "Developer", "Executive Producer"}:
            crew.append(Credit(name=name, role="crew", job=job))
    crew.sort(key=lambda c: crew_rank(c.job))
    return (*cast, *crew[:10])


def _seasons(embedded: dict[str, Any]) -> tuple[SeasonData, ...]:
    by_season: dict[int, dict[int, EpisodeData]] = defaultdict(dict)
    for row in embedded.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        season, number = int_or_none(row.get("season")), int_or_none(row.get("number"))
        if season is None or number is None:
            continue  # TVmaze "specials" have no number, so they cannot be ordered
        runtime = int_or_none(row.get("runtime"), minimum=1, maximum=2000)
        image = row.get("image")
        by_season[season][number] = EpisodeData(
            number=number,
            title=clean_text(row.get("name")),
            overview=clean_text(row.get("summary")),
            air_date=parse_date(row.get("airdate")),
            runtime_seconds=runtime * 60 if runtime else None,
            still_ref=_image_ref(image.get("medium")) if isinstance(image, dict) else None,
            external_id=str(row["id"]) if isinstance(row.get("id"), int) else None,
        )

    seasons = {}
    for row in embedded.get("seasons") or []:
        if isinstance(row, dict) and (number := int_or_none(row.get("number"))) is not None:
            seasons[number] = row

    result = []
    for number in sorted(set(by_season) | set(seasons)):
        info = seasons.get(number, {})
        episodes = by_season.get(number, {})
        result.append(
            SeasonData(
                number=number,
                title=clean_text(info.get("name")) or f"Season {number}",
                overview=clean_text(info.get("summary")),
                air_date=parse_date(info.get("premiereDate")),
                poster_ref=_poster(info.get("image")),
                external_id=str(info["id"]) if isinstance(info.get("id"), int) else None,
                episodes=tuple(episodes[n] for n in sorted(episodes)),
            )
        )
    return tuple(result)


def _backdrop(images: Any) -> str | None:
    if not isinstance(images, list):
        return None
    backgrounds = [i for i in images if isinstance(i, dict) and i.get("type") == "background"]
    backgrounds.sort(key=lambda i: not i.get("main"))
    for image in backgrounds:
        resolutions = image.get("resolutions")
        if isinstance(resolutions, dict):
            for size in ("original", "medium"):
                block = resolutions.get(size)
                if isinstance(block, dict) and (ref := _image_ref(block.get("url"))):
                    return ref
    return None
