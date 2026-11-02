"""The metadata provider contract.

Provider responses are untrusted: adapters turn them into these plain types, and
nothing outside an adapter ever sees a provider's wire format. Metadata describes a
title. It never authorizes or triggers media acquisition.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal, Protocol, runtime_checkable

from app.domain.enums import MediaType

MediaTypeFilter = Literal["movie", "series", "documentary"]


@dataclass(frozen=True, slots=True)
class Candidate:
    provider: str
    external_id: str
    media_type: MediaType
    is_documentary: bool
    title: str
    original_title: str | None = None
    overview: str | None = None
    year: int | None = None
    language: str | None = None
    genres: tuple[str, ...] = ()
    poster_ref: str | None = None
    backdrop_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Credit:
    name: str
    role: Literal["cast", "crew"]
    job: str | None = None
    character: str | None = None


@dataclass(frozen=True, slots=True)
class EpisodeData:
    number: int
    title: str | None = None
    overview: str | None = None
    air_date: date | None = None
    runtime_seconds: int | None = None
    still_ref: str | None = None
    external_id: str | None = None


@dataclass(frozen=True, slots=True)
class SeasonData:
    number: int
    title: str | None = None
    overview: str | None = None
    air_date: date | None = None
    poster_ref: str | None = None
    external_id: str | None = None
    episodes: tuple[EpisodeData, ...] = ()


@dataclass(frozen=True, slots=True)
class Details:
    provider: str
    external_id: str
    media_type: MediaType
    is_documentary: bool
    title: str
    original_title: str | None = None
    overview: str | None = None
    release_date: date | None = None
    year: int | None = None
    runtime_seconds: int | None = None
    genres: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    credits: tuple[Credit, ...] = ()
    seasons: tuple[SeasonData, ...] = ()
    poster_ref: str | None = None
    backdrop_ref: str | None = None
    age_rating: str | None = None
    rating: float | None = None
    rating_source: str | None = None
    attribution: str = field(default="")


@runtime_checkable
class MetadataProvider(Protocol):
    provider_id: str
    display_name: str
    attribution: str

    @property
    def configured(self) -> bool: ...

    @property
    def supported_types(self) -> frozenset[MediaType]: ...

    async def search(self, query: str) -> list[Candidate]: ...

    async def get_details(self, external_id: str) -> Details: ...

    def image_url(self, ref: str) -> str | None:
        """Maps an artwork reference to a URL on the provider's image host.

        Returns None for anything that is not a well-formed reference, which makes
        this the allow-list that stops artwork fetching from becoming an SSRF path.
        """
        ...

    def is_valid_external_id(self, external_id: str) -> bool: ...
