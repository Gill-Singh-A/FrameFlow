from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from app.core.config import Settings
from app.domain.enums import MediaType
from app.providers.metadata.base import Credit, EpisodeData, SeasonData
from app.providers.metadata.normalize import clean_text, genre_name
from app.providers.metadata.registry import MetadataRegistry, build_registry
from app.providers.metadata.tmdb import TmdbProvider, _credits, _series_runtime
from app.providers.metadata.tvmaze import TvmazeProvider
from app.providers.resilient import ProviderError, ProviderNotFoundError
from tests.fake_upstream import TMDB_KEY, FakeUpstream, tmdb_row


@pytest.fixture
def registry(upstream: FakeUpstream, make_settings: Callable[..., Settings]) -> MetadataRegistry:
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    return build_registry(make_settings(), client)


@pytest.fixture
def tmdb(registry: MetadataRegistry) -> TmdbProvider:
    provider = registry.get("tmdb")
    assert isinstance(provider, TmdbProvider)
    return provider


@pytest.fixture
def tvmaze(registry: MetadataRegistry) -> TvmazeProvider:
    provider = registry.get("tvmaze")
    assert isinstance(provider, TvmazeProvider)
    return provider


async def test_tmdb_search_maps_types_and_documentaries(tmdb: TmdbProvider) -> None:
    results = {c.external_id: c for c in await tmdb.search("x")}
    assert results["movie/603"].media_type == MediaType.MOVIE
    assert results["movie/603"].genres == ("Drama",)
    assert results["tv/100"].media_type == MediaType.SERIES
    assert results["tv/100"].is_documentary is True
    assert results["movie/200"].media_type == MediaType.DOCUMENTARY


async def test_tmdb_person_results_expand_to_known_works(
    tmdb: TmdbProvider, upstream: FakeUpstream
) -> None:
    upstream.tmdb_search = [
        {"media_type": "person", "name": "Keanu", "known_for": [tmdb_row(603, "The Matrix")]}
    ]
    assert [c.title for c in await tmdb.search("keanu")] == ["The Matrix"]


async def test_tmdb_drops_adult_malformed_and_people_only_rows(
    tmdb: TmdbProvider, upstream: FakeUpstream
) -> None:
    upstream.tmdb_search = [
        {**tmdb_row(1, "Adult"), "adult": True},
        {"media_type": "movie", "id": "not-an-int", "title": "Bad"},
        {"media_type": "movie", "id": 5},
        "garbage",  # type: ignore[list-item]
        tmdb_row(2, "Fine"),
    ]
    assert [c.title for c in await tmdb.search("x")] == ["Fine"]


async def test_tmdb_rejects_hostile_image_paths(tmdb: TmdbProvider, upstream: FakeUpstream) -> None:
    row = tmdb_row(2, "Fine")
    row["poster_path"] = "/../../etc/passwd"
    upstream.tmdb_search = [row]
    assert (await tmdb.search("x"))[0].poster_ref is None


async def test_tmdb_v3_key_is_a_param_and_v4_token_is_a_header(
    upstream: FakeUpstream, make_settings: Callable[..., Settings]
) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    await build_registry(make_settings(), client).all[0].search("x")
    assert upstream.requests[0].url.params["api_key"] == TMDB_KEY

    upstream.requests.clear()
    await build_registry(make_settings(tmdb_api_key="eyJtoken"), client).all[0].search("x")
    assert "api_key" not in upstream.requests[0].url.params
    assert upstream.requests[0].headers["authorization"] == "Bearer eyJtoken"


async def test_tmdb_default_host_avoids_the_blocked_hostname(
    tmdb: TmdbProvider, upstream: FakeUpstream
) -> None:
    await tmdb.search("x")
    assert upstream.requests[0].url.host == "api.tmdb.org"


async def test_tmdb_unconfigured_makes_no_requests(
    upstream: FakeUpstream, make_settings: Callable[..., Settings]
) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    provider = build_registry(make_settings(tmdb_api_key=None), client).all[0]
    assert provider.configured is False
    with pytest.raises(ProviderError) as caught:
        await provider.search("x")
    assert caught.value.kind == "not_configured"
    assert upstream.requests == []


async def test_tmdb_movie_details(tmdb: TmdbProvider) -> None:
    details = await tmdb.get_details("movie/603")
    assert details.runtime_seconds == 136 * 60
    assert details.languages == ("en", "fr")
    assert details.age_rating == "R"
    assert details.rating_source == "TMDB user score"
    assert [c.name for c in details.credits] == ["Keanu Reeves", "Lana Wachowski"]


async def test_tmdb_series_seasons_and_episodes_are_ordered(tmdb: TmdbProvider) -> None:
    details = await tmdb.get_details("tv/100")
    assert details.is_documentary is True
    assert details.media_type == MediaType.SERIES
    assert sorted(s.number for s in details.seasons) == [1, 2]
    assert [e.number for e in details.seasons[0].episodes] == [1, 2]


def test_tmdb_series_runtime_falls_back_to_typical_episode() -> None:
    show: dict[str, object] = {"episode_run_time": []}
    specials = SeasonData(number=0, episodes=(EpisodeData(1, runtime_seconds=60),))
    regular = SeasonData(
        number=1,
        episodes=(
            EpisodeData(1, runtime_seconds=2700),
            EpisodeData(2, runtime_seconds=2880),
            EpisodeData(3),
            EpisodeData(4, runtime_seconds=2880),
        ),
    )
    assert _series_runtime({"episode_run_time": [60]}, (regular,)) == 3600
    assert _series_runtime(show, (specials, regular)) == 2880
    assert _series_runtime(show, ()) is None


def test_tmdb_crew_lists_identifying_credits_first_without_duplicates() -> None:
    people = _credits(
        {
            "cast": [],
            "crew": [
                {"name": "Producer", "job": "Executive Producer"},
                {"name": "Maker", "job": "Creator"},
                {"name": "Lana", "job": "Director"},
                {"name": "Grip", "job": "Key Grip"},
            ],
        },
        (Credit(name="Maker", role="crew", job="Creator"),),
    )
    assert [(c.name, c.job) for c in people] == [
        ("Lana", "Director"),
        ("Maker", "Creator"),
        ("Producer", "Executive Producer"),
    ]


async def test_tmdb_invalid_id_never_reaches_the_network(
    tmdb: TmdbProvider, upstream: FakeUpstream
) -> None:
    with pytest.raises(ProviderNotFoundError):
        await tmdb.get_details("movie/../../secret")
    assert upstream.requests == []


async def test_tvmaze_search_cleans_html(tvmaze: TvmazeProvider) -> None:
    candidate = (await tvmaze.search("slow"))[0]
    assert candidate.overview == "Spies in trouble & disgrace. alert(1)"
    assert candidate.language == "en"
    assert candidate.poster_ref == "uploads/images/medium_portrait/1/82.jpg"


async def test_tvmaze_requests_repeated_embeds(
    tvmaze: TvmazeProvider, upstream: FakeUpstream
) -> None:
    await tvmaze.get_details("82")
    assert upstream.requests[0].url.params.get_list("embed[]") == [
        "seasons",
        "episodes",
        "cast",
        "crew",
        "images",
    ]


async def test_tvmaze_details(tvmaze: TvmazeProvider) -> None:
    details = await tvmaze.get_details("82")
    assert details.backdrop_ref == "uploads/images/original_untouched/2/82.jpg"
    assert details.rating == 8.1
    assert [(c.name, c.role) for c in details.credits] == [
        ("Gary Oldman", "cast"),
        ("Will Smith", "crew"),
    ]
    episodes = details.seasons[0].episodes
    assert [e.number for e in episodes] == [1, 2]  # order comes from numbers, not the payload


async def test_tvmaze_ignores_images_on_foreign_hosts(
    tvmaze: TvmazeProvider, upstream: FakeUpstream
) -> None:
    show = upstream.tvmaze_show(9, "X", 2020)
    show["image"] = {"medium": "https://169.254.169.254/uploads/images/a/1/2.jpg"}
    upstream.tvmaze_search = [{"show": show}]
    assert (await tvmaze.search("x"))[0].poster_ref is None


@pytest.mark.parametrize(
    "ref",
    [
        "../../etc/passwd",
        "w500/../secret.jpg",
        "w500/a.jpg/../../b.jpg",
        "w99999/a.jpg",
        "w500/a.svg",
        "http://169.254.169.254/latest",
        "",
    ],
)
def test_image_allow_list_rejects(tmdb: TmdbProvider, tvmaze: TvmazeProvider, ref: str) -> None:
    assert tmdb.image_url(ref) is None
    assert tvmaze.image_url(ref) is None


def test_genre_spellings_are_unified_across_providers() -> None:
    assert genre_name("Science-Fiction") == genre_name("Science Fiction") == "Science Fiction"
    assert genre_name("Sci-Fi & Fantasy") == "Science Fiction"
    assert genre_name("Drama") == "Drama"


def test_clean_text_handles_non_strings_and_double_encoded_markup() -> None:
    assert clean_text(None) is None
    assert clean_text(5) is None
    assert clean_text("&lt;img src=x onerror=alert(1)&gt;Hi") == "Hi"
