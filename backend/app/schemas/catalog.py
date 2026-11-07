from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.domain.enums import MediaType
from app.schemas.sources import SourceOut


class RailProgress(BaseModel):
    fraction: float
    position_seconds: float
    duration_seconds: float


class Card(BaseModel):
    id: str
    media_type: MediaType
    is_documentary: bool
    title: str
    year: int | None
    overview: str | None
    genres: list[str]
    poster_url: str | None
    backdrop_url: str | None
    in_my_list: bool
    progress: RailProgress | None = None
    # Continue Watching: the episode to resume, or the next one ("up next").
    episode_id: str | None = None
    episode_label: str | None = None
    episode_title: str | None = None
    is_up_next: bool = False


class MediaRail(BaseModel):
    kind: Literal["media"] = "media"
    id: str
    title: str
    items: list[Card]


class GenreCount(BaseModel):
    name: str
    count: int


class GenreRail(BaseModel):
    kind: Literal["genres"] = "genres"
    id: str
    title: str
    genres: list[GenreCount]


Rail = Annotated[MediaRail | GenreRail, Field(discriminator="kind")]


class HomeResponse(BaseModel):
    featured: Card | None
    rails: list[Rail]
    library_size: int


class CreditOut(BaseModel):
    name: str
    role: Literal["cast", "crew"]
    job: str | None = None
    character: str | None = None


class EpisodeOut(BaseModel):
    id: str
    episode_number: int
    title: str | None
    overview: str | None
    air_date: date | None
    runtime_seconds: int | None
    still_url: str | None
    progress: RailProgress | None = None
    is_watched: bool = False


class SeasonOut(BaseModel):
    id: str
    season_number: int
    title: str | None
    overview: str | None
    air_date: date | None
    poster_url: str | None
    episodes: list[EpisodeOut]


class ExternalRating(BaseModel):
    value: float
    scale: int = 10
    source: str
    retrieved_at: datetime | None


class MetadataMatch(BaseModel):
    provider: str | None
    external_id: str | None
    confidence: float | None
    attribution: str | None


class UpNextOut(BaseModel):
    episode_id: str
    season_number: int
    episode_number: int
    label: str
    title: str | None
    resume: bool
    position_seconds: float


class MediaDetail(Card):
    original_title: str | None
    release_date: date | None
    runtime_seconds: int | None
    languages: list[str]
    credits: list[CreditOut]
    age_rating: str | None
    rating: ExternalRating | None
    seasons: list[SeasonOut]
    up_next: UpNextOut | None
    sources: list[SourceOut]
    metadata: MetadataMatch
    created_at: datetime


class SearchResult(BaseModel):
    """A title found by a metadata provider.

    `media_id` is set when the title is already in the library. A result describes
    a title only: it carries no source, so it can never be played from here.
    """

    provider: str
    provider_name: str
    external_id: str
    media_type: MediaType
    is_documentary: bool
    title: str
    year: int | None
    overview: str | None
    language: str | None
    genres: list[str]
    poster_url: str | None
    media_id: str | None


class ProviderSearchStatus(BaseModel):
    provider: str
    display_name: str
    status: Literal["ok", "cached", "unavailable", "not_configured"]
    message: str | None = None


class SearchResponse(BaseModel):
    query: str
    library: list[Card]
    discovered: list[SearchResult]
    providers: list[ProviderSearchStatus]


class MatchCandidate(SearchResult):
    confidence: float


class CandidatesResponse(BaseModel):
    candidates: list[MatchCandidate]
    providers: list[ProviderSearchStatus]


class AddToLibraryRequest(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    external_id: str = Field(min_length=1, max_length=64)


class AddToLibraryResponse(BaseModel):
    id: str
    created: bool


class ConfirmMatchRequest(AddToLibraryRequest):
    confidence: float = Field(default=1.0, ge=0, le=1)


class MyListRequest(BaseModel):
    in_list: bool


class MyListResponse(BaseModel):
    in_my_list: bool
