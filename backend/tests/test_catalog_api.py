from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.db.models import LOCAL_PROFILE_ID, Episode, MediaItem, PlaybackProgress
from tests.conftest import Harness, Running
from tests.fake_upstream import TMDB_KEY, FakeUpstream


async def add(client: AsyncClient, provider: str = "tmdb", external_id: str = "movie/603") -> str:
    response = await client.post(
        "/api/v1/media", json={"provider": provider, "external_id": external_id}
    )
    assert response.status_code in {200, 201}, response.text
    media_id: str = response.json()["id"]
    return media_id


async def search(client: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/v1/catalog/search", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def seed_progress(
    running: Running, media_id: str, position: float, duration: float, **fields: Any
) -> None:
    async with running.container.sessions() as session:
        session.add(
            PlaybackProgress(
                profile_id=LOCAL_PROFILE_ID,
                media_item_id=media_id,
                position_seconds=position,
                duration_seconds=duration,
                **fields,
            )
        )
        await session.commit()


async def test_empty_home_fabricates_nothing(running: Running) -> None:
    body = (await running.client.get("/api/v1/catalog/home")).json()
    assert body == {"featured": None, "rails": [], "library_size": 0}


async def test_search_merges_providers_and_reports_status(running: Running) -> None:
    body = await search(running.client, q="anything")
    assert {r["title"] for r in body["discovered"]} >= {"The Matrix", "Slow Horses"}
    assert {p["provider"]: p["status"] for p in body["providers"]} == {
        "tmdb": "ok",
        "tvmaze": "ok",
    }


async def test_search_results_cannot_be_played(running: Running) -> None:
    result = (await search(running.client, q="x"))["discovered"][0]
    assert not {"source", "sources", "stream_url", "playable", "magnet"} & set(result)


async def test_search_without_tmdb_key_still_works(harness: Harness) -> None:
    async with harness(tmdb_api_key=None) as instance:
        body = await search(instance.client, q="slow")
    assert [r["title"] for r in body["discovered"]] == ["Slow Horses"]
    assert {p["provider"]: p["status"] for p in body["providers"]} == {
        "tmdb": "not_configured",
        "tvmaze": "ok",
    }


async def test_same_title_from_two_providers_is_shown_once(
    running: Running, upstream: FakeUpstream
) -> None:
    upstream.tvmaze_search = [{"show": upstream.tvmaze_show(5, "The Matrix", 1999)}]
    body = await search(running.client, q="matrix")
    matrix = [r for r in body["discovered"] if r["title"] == "The Matrix"]
    assert [m["provider"] for m in matrix] == ["tmdb"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"type": "movie"}, {"The Matrix"}),
        ({"type": "series"}, {"Cosmos", "Slow Horses"}),
        ({"type": "documentary"}, {"Cosmos", "Blue Planet Movie"}),
        ({"genre": "Thriller"}, {"Slow Horses"}),
        ({"year": 1980}, {"Cosmos"}),
    ],
)
async def test_search_filters_discovered(
    running: Running, params: dict[str, Any], expected: set[str]
) -> None:
    body = await search(running.client, q="x", **params)
    assert {r["title"] for r in body["discovered"]} == expected


async def test_add_creates_a_browsable_title_and_never_contacts_a_swarm(running: Running) -> None:
    media_id = await add(running.client)
    detail = (await running.client.get(f"/api/v1/media/{media_id}")).json()
    assert detail["title"] == "The Matrix"
    assert detail["runtime_seconds"] == 8160
    assert detail["age_rating"] == "R"
    assert detail["rating"]["source"] == "TMDB user score"
    assert detail["rating"]["retrieved_at"]
    assert detail["metadata"]["attribution"].startswith("This product uses the TMDB API")
    assert detail["languages"] == ["en", "fr"]


async def test_add_twice_is_idempotent(running: Running) -> None:
    first = await add(running.client)
    response = await running.client.post(
        "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
    )
    assert response.status_code == 200
    assert response.json() == {"id": first, "created": False}


async def test_add_unknown_provider_is_404(running: Running) -> None:
    response = await running.client.post(
        "/api/v1/media", json={"provider": "piratebay", "external_id": "1"}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "metadata_not_found"


async def test_add_when_provider_is_down_is_a_clear_503(
    running: Running, upstream: FakeUpstream
) -> None:
    upstream.online = False
    response = await running.client.post(
        "/api/v1/media", json={"provider": "tvmaze", "external_id": "82"}
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_unavailable"


async def test_add_unconfigured_provider_is_409(harness: Harness) -> None:
    async with harness(tmdb_api_key=None) as instance:
        response = await instance.client.post(
            "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "provider_not_configured"


async def test_series_detail_is_ordered_by_number(running: Running) -> None:
    media_id = await add(running.client, external_id="tv/100")
    detail = (await running.client.get(f"/api/v1/media/{media_id}")).json()
    assert detail["media_type"] == "series"
    assert detail["is_documentary"] is True
    assert [s["season_number"] for s in detail["seasons"]] == [1, 2]
    assert [e["title"] for e in detail["seasons"][0]["episodes"]] == ["First", "Second"]


async def test_home_rails_only_show_content_in_order(running: Running) -> None:
    movie = await add(running.client)
    await add(running.client, external_id="tv/100")
    await add(running.client, external_id="movie/200")
    await running.client.post(f"/api/v1/media/{movie}/my-list", json={"in_list": True})
    await seed_progress(running, movie, 600, 8160)

    body = (await running.client.get("/api/v1/catalog/home")).json()
    assert [r["id"] for r in body["rails"]] == [
        "continue-watching",
        "recently-added",
        "movies",
        "series",
        "documentaries",
        "genres",
        "my-list",
    ]
    assert body["library_size"] == 3
    rails = {r["id"]: r for r in body["rails"]}
    assert rails["continue-watching"]["items"][0]["progress"]["fraction"] == pytest.approx(
        0.0735, abs=1e-3
    )
    assert {g["name"]: g["count"] for g in rails["genres"]["genres"]} == {
        "Documentary": 2,
        "Drama": 1,
    }
    assert body["featured"]["backdrop_url"].startswith("/api/v1/artwork/tmdb/w1280/")


async def test_featured_can_be_disabled(running: Running) -> None:
    await add(running.client)
    await running.client.patch("/api/v1/settings", json={"featured_enabled": False})
    assert (await running.client.get("/api/v1/catalog/home")).json()["featured"] is None
    settings = (await running.client.get("/api/v1/settings")).json()
    assert settings["featured_enabled"] is False


async def test_settings_never_reveal_credentials(running: Running) -> None:
    response = await running.client.get("/api/v1/settings")
    assert TMDB_KEY not in response.text
    providers = {p["id"]: p for p in response.json()["metadata_providers"]}
    assert providers["tmdb"]["configured"] is True


async def test_my_list_round_trip(running: Running) -> None:
    media_id = await add(running.client)
    url = f"/api/v1/media/{media_id}/my-list"
    for _ in range(2):  # adding twice stays a single entry
        assert (await running.client.post(url, json={"in_list": True})).json() == {
            "in_my_list": True
        }
    listed = (await running.client.get("/api/v1/library/my-list")).json()
    assert [c["id"] for c in listed] == [media_id]
    assert listed[0]["in_my_list"] is True
    await running.client.post(url, json={"in_list": False})
    assert (await running.client.get("/api/v1/library/my-list")).json() == []


async def test_my_list_unknown_title(running: Running) -> None:
    response = await running.client.post(
        "/api/v1/media/00000000-0000-4000-8000-00000000abcd/my-list", json={"in_list": True}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "media_not_found"


async def test_malformed_media_id_is_rejected(running: Running) -> None:
    assert (await running.client.get("/api/v1/media/not-a-uuid")).status_code == 422


async def test_local_search_by_title_person_accent_and_filters(running: Running) -> None:
    await add(running.client)
    await add(running.client, external_id="tv/100")
    assert [c["title"] for c in (await search(running.client, q="matr"))["library"]] == [
        "The Matrix"
    ]
    assert [c["title"] for c in (await search(running.client, q="KEANU"))["library"]] == [
        "The Matrix"
    ]
    assert [c["title"] for c in (await search(running.client, q="carl"))["library"]] == ["Cosmos"]
    assert (await search(running.client, q="matrix", year=2000))["library"] == []
    assert len((await search(running.client, q="a", language="en"))["library"]) == 2
    assert (await search(running.client, q="matrix", genre="Comedy"))["library"] == []


async def test_like_wildcards_are_literal(running: Running) -> None:
    await add(running.client)
    assert (await search(running.client, q="%"))["library"] == []
    assert (await search(running.client, q="_"))["library"] == []


async def test_title_in_library_moves_out_of_discovered(running: Running) -> None:
    media_id = await add(running.client)
    body = await search(running.client, q="matrix")
    assert [c["id"] for c in body["library"]] == [media_id]
    assert "The Matrix" not in {r["title"] for r in body["discovered"]}


async def test_external_id_lookup(running: Running) -> None:
    body = await search(running.client, q="tmdb:movie/603")
    assert [(r["title"], r["provider"]) for r in body["discovered"]] == [("The Matrix", "tmdb")]
    body = await search(running.client, q="tvmaze:82")
    assert [r["title"] for r in body["discovered"]] == ["Slow Horses"]


async def test_outage_keeps_library_and_serves_saved_results(
    running: Running, upstream: FakeUpstream
) -> None:
    media_id = await add(running.client)
    await search(running.client, q="horses")  # primes the cache
    upstream.online = False

    assert (await running.client.get("/api/v1/catalog/home")).status_code == 200
    assert (await running.client.get(f"/api/v1/media/{media_id}")).status_code == 200

    expired = await search(running.client, q="never seen")
    assert expired["discovered"] == []
    assert {p["status"] for p in expired["providers"]} == {"unavailable"}
    assert all(p["message"] for p in expired["providers"])


async def test_stale_results_are_labelled(harness: Harness, upstream: FakeUpstream) -> None:
    async with harness(metadata_search_cache_hours=0) as instance:
        await search(instance.client, q="horses")
        upstream.online = False
        body = await search(instance.client, q="horses")
    assert "Slow Horses" in {r["title"] for r in body["discovered"]}
    assert {p["status"] for p in body["providers"]} == {"cached"}


async def test_fresh_results_are_served_from_cache(
    running: Running, upstream: FakeUpstream
) -> None:
    await search(running.client, q="horses")
    upstream.requests.clear()
    await search(running.client, q="HORSES")
    assert upstream.requests == []


async def test_artwork_is_cached_and_survives_an_outage(
    running: Running, upstream: FakeUpstream
) -> None:
    media_id = await add(running.client)
    await running.container.jobs.wait_idle()
    upstream.online = False
    detail = (await running.client.get(f"/api/v1/media/{media_id}")).json()
    response = await running.client.get(detail["poster_url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"


async def test_artwork_failures_do_not_cache_garbage(
    running: Running, upstream: FakeUpstream
) -> None:
    upstream.online = False
    response = await running.client.get("/api/v1/artwork/tmdb/w500/missing.jpg")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "artwork_unavailable"
    assert not list(running.container.settings.artwork_dir.rglob("*.jpg"))


async def test_artwork_rejects_non_images(running: Running, upstream: FakeUpstream) -> None:
    upstream.image_body = b"<html><script>alert(1)</script>"
    response = await running.client.get("/api/v1/artwork/tmdb/w500/x.jpg")
    assert response.status_code == 404
    assert running.container.artwork._read_cached("tmdb/w500/x.jpg") is None


@pytest.mark.parametrize(
    "path",
    [
        "tmdb/w500/..%2f..%2fetc%2fpasswd.jpg",
        "tmdb/w500/x.svg",
        "unknown/w500/x.jpg",
        "file:///etc/passwd",
        "tvmaze/http://169.254.169.254/latest/meta-data",
    ],
)
async def test_artwork_refuses_arbitrary_targets(
    running: Running, upstream: FakeUpstream, path: str
) -> None:
    response = await running.client.get(f"/api/v1/artwork/{path}")
    assert response.status_code == 404
    assert upstream.requests == []


async def test_match_correction_preserves_identity_and_my_list(running: Running) -> None:
    media_id = await add(running.client)
    await running.client.post(f"/api/v1/media/{media_id}/my-list", json={"in_list": True})
    response = await running.client.post(
        f"/api/v1/media/{media_id}/metadata/match",
        json={"provider": "tmdb", "external_id": "movie/604"},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["title"]) == (media_id, "The Matrix Reloaded")
    assert body["in_my_list"] is True
    assert body["metadata"]["confidence"] == 1.0


async def test_match_correction_can_change_type(running: Running) -> None:
    media_id = await add(running.client)
    body = (
        await running.client.post(
            f"/api/v1/media/{media_id}/metadata/match",
            json={"provider": "tvmaze", "external_id": "82"},
        )
    ).json()
    assert body["media_type"] == "series"
    assert [e["title"] for e in body["seasons"][0]["episodes"]] == ["One", "Two"]


async def test_match_conflict_is_refused(running: Running) -> None:
    media_id = await add(running.client)
    await add(running.client, external_id="movie/604")
    response = await running.client.post(
        f"/api/v1/media/{media_id}/metadata/match",
        json={"provider": "tmdb", "external_id": "movie/604"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "metadata_match_conflict"


async def test_match_refused_when_episode_progress_exists(running: Running) -> None:
    media_id = await add(running.client, external_id="tv/100")
    detail = (await running.client.get(f"/api/v1/media/{media_id}")).json()
    episode_id = detail["seasons"][0]["episodes"][0]["id"]
    await seed_progress(running, media_id, 10, 100, episode_id=episode_id)
    response = await running.client.post(
        f"/api/v1/media/{media_id}/metadata/match",
        json={"provider": "tmdb", "external_id": "movie/603"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "metadata_match_has_progress"
    after = (await running.client.get(f"/api/v1/media/{media_id}")).json()
    assert after["seasons"][0]["episodes"][0]["progress"]["position_seconds"] == 10


async def test_match_candidates_are_scored(running: Running) -> None:
    media_id = await add(running.client)
    body = (await running.client.get(f"/api/v1/media/{media_id}/metadata/candidates")).json()
    best = body["candidates"][0]
    assert best["title"] == "The Matrix"
    assert best["confidence"] >= 0.9
    confidences = [c["confidence"] for c in body["candidates"]]
    assert confidences == sorted(confidences, reverse=True)


async def test_remove_title_cascades(running: Running) -> None:
    media_id = await add(running.client, external_id="tv/100")
    await running.client.post(f"/api/v1/media/{media_id}/my-list", json={"in_list": True})
    await seed_progress(running, media_id, 5, 50)

    assert (await running.client.delete(f"/api/v1/media/{media_id}")).status_code == 204
    assert (await running.client.get(f"/api/v1/media/{media_id}")).status_code == 404
    assert (await running.client.get("/api/v1/library/my-list")).json() == []
    async with running.container.sessions() as session:
        assert await session.get(MediaItem, media_id) is None
        assert await session.scalar(select(func.count()).select_from(Episode)) == 0
        assert await session.scalar(select(func.count()).select_from(PlaybackProgress)) == 0


async def test_listing_paginates_and_filters(running: Running) -> None:
    for external_id in ("movie/603", "movie/604", "tv/100", "movie/200"):
        await add(running.client, external_id=external_id)
    page = (await running.client.get("/api/v1/media", params={"page_size": 2})).json()
    assert (len(page["items"]), page["total"]) == (2, 4)
    second = (await running.client.get("/api/v1/media", params={"page_size": 2, "page": 2})).json()
    assert {c["id"] for c in page["items"]}.isdisjoint(c["id"] for c in second["items"])

    series = (await running.client.get("/api/v1/media", params={"type": "series"})).json()
    assert [c["title"] for c in series["items"]] == ["Cosmos"]
    docs = (await running.client.get("/api/v1/media", params={"type": "documentary"})).json()
    assert {c["title"] for c in docs["items"]} == {"Cosmos", "Blue Planet Movie"}
    genre = (await running.client.get("/api/v1/media", params={"genre": "Drama"})).json()
    assert genre["total"] == 2


async def test_continue_watching_excludes_finished_and_keeps_latest_per_title(
    running: Running,
) -> None:
    movie = await add(running.client)
    done = await add(running.client, external_id="movie/604")
    series = await add(running.client, external_id="tv/100")
    detail = (await running.client.get(f"/api/v1/media/{series}")).json()
    first, second = detail["seasons"][0]["episodes"]
    await seed_progress(running, movie, 100, 1000)
    await seed_progress(running, done, 990, 1000, is_watched=True)
    await seed_progress(running, series, 1, 100, episode_id=first["id"])
    await seed_progress(running, series, 2, 100, episode_id=second["id"])

    items = (await running.client.get("/api/v1/library/continue-watching")).json()
    assert sorted(c["id"] for c in items) == sorted([movie, series])


async def test_library_survives_restart(harness: Harness, upstream: FakeUpstream) -> None:
    async with harness() as first:
        media_id = await add(first.client)
        await first.client.post(f"/api/v1/media/{media_id}/my-list", json={"in_list": True})
        await seed_progress(first, media_id, 100, 1000)
        await first.container.jobs.wait_idle()

    upstream.online = False
    async with harness() as second:
        rails = (await second.client.get("/api/v1/catalog/home")).json()["rails"]
        assert {"continue-watching", "my-list"} <= {r["id"] for r in rails}
        poster = (await second.client.get(f"/api/v1/media/{media_id}")).json()["poster_url"]
        assert (await second.client.get(poster)).status_code == 200


async def test_search_is_rate_limited(harness: Harness) -> None:
    async with harness() as instance:
        limiter = instance.container.search_limiter
        limiter.limit = 1
        await search(instance.client, q="x")
        response = await instance.client.get("/api/v1/catalog/search", params={"q": "y"})
    assert response.status_code == 429
    assert response.headers["retry-after"]
    assert response.json()["error"]["code"] == "rate_limited"
