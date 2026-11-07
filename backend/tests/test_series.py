"""Episode order, Up Next, Continue Watching for series, and the next-episode lookup."""

from __future__ import annotations

from typing import Any

from app.services import progress as progress_service
from tests.conftest import Harness, Running
from tests.torrent_fixtures import craft_torrent, multi_file_info

TORRENT = {"content-type": "application/x-bittorrent"}


async def add_cosmos(app: Running) -> tuple[str, dict[tuple[int, int], str]]:
    media_id = (
        await app.client.post("/api/v1/media", json={"provider": "tmdb", "external_id": "tv/100"})
    ).json()["id"]
    detail = (await app.client.get(f"/api/v1/media/{media_id}")).json()
    episodes = {
        (season["season_number"], episode["episode_number"]): episode["id"]
        for season in detail["seasons"]
        for episode in season["episodes"]
    }
    return media_id, episodes


async def watch(
    app: Running, media_id: str, episode_id: str, position: float, duration: float = 3000
) -> None:
    async with app.container.sessions() as session:
        await progress_service.record_progress(
            session,
            media_id=media_id,
            episode_id=episode_id,
            position=position,
            duration=duration,
            threshold=0.9,
        )


async def up_next(app: Running, media_id: str) -> dict[str, Any] | None:
    detail = (await app.client.get(f"/api/v1/media/{media_id}")).json()
    result: dict[str, Any] | None = detail["up_next"]
    return result


async def continuing(app: Running) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = (await app.client.get("/api/v1/library/continue-watching")).json()
    return cards


async def test_up_next_follows_metadata_order(harness: Harness) -> None:
    async with harness() as app:
        media_id, episodes = await add_cosmos(app)
        first = await up_next(app, media_id)
        assert first is not None
        assert (first["label"], first["resume"]) == ("S1 E1", False)
        assert await continuing(app) == []  # nothing started yet

        await watch(app, media_id, episodes[(1, 1)], 2900)  # finished
        nxt = await up_next(app, media_id)
        assert nxt is not None and nxt["label"] == "S1 E2" and not nxt["resume"]
        [card] = await continuing(app)
        assert card["id"] == media_id
        assert card["is_up_next"] and card["episode_label"] == "S1 E2"
        assert card["episode_id"] == episodes[(1, 2)]
        assert card["progress"] is None

        await watch(app, media_id, episodes[(1, 2)], 600)  # partway
        resume = await up_next(app, media_id)
        assert resume is not None
        assert (resume["label"], resume["resume"], resume["position_seconds"]) == (
            "S1 E2",
            True,
            600,
        )
        [card] = await continuing(app)
        assert not card["is_up_next"] and card["progress"]["position_seconds"] == 600

        # The end of a season leads into the next one.
        await watch(app, media_id, episodes[(1, 2)], 2950)
        crossing = await up_next(app, media_id)
        assert crossing is not None and crossing["label"] == "S2 E1"

        # After the finale there is nothing up next, and the show leaves the rail.
        await watch(app, media_id, episodes[(2, 2)], 2990)
        assert await up_next(app, media_id) is None
        assert await continuing(app) == []


async def test_movies_have_no_up_next(harness: Harness) -> None:
    async with harness() as app:
        media_id = (
            await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
        ).json()["id"]
        assert await up_next(app, media_id) is None


async def start_episode(app: Running, source_id: str, file_index: int) -> dict[str, Any]:
    response = await app.client.post(
        "/api/v1/playback/sessions", json={"source_id": source_id, "file_index": file_index}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_next_episode_prefers_the_current_source(harness: Harness) -> None:
    pack = craft_torrent(multi_file_info([[b"Cosmos.S01E02.mkv"], [b"Cosmos.S01E01.mkv"]]))
    async with harness() as app:
        media_id, episodes = await add_cosmos(app)
        source = (
            await app.client.post(
                "/api/v1/sources/import/torrent",
                content=pack,
                params={"rights_confirmed": "true", "media_id": media_id},
                headers=TORRENT,
            )
        ).json()
        source = (await app.client.get(f"/api/v1/sources/{source['id']}")).json()
        files = {f["episode_id"]: f["index"] for f in source["files"]}
        session = await start_episode(app, source["id"], files[episodes[(1, 1)]])
        headers = {"X-Playback-Token": session["token"]}
        url = f"/api/v1/playback/sessions/{session['id']}/next-episode"
        following = (await app.client.get(url, headers=headers)).json()
        assert following["label"] == "S1 E2"
        assert following["available"] and following["source_id"] == source["id"]
        assert following["file_index"] == files[episodes[(1, 2)]]
        await app.client.delete(f"/api/v1/playback/sessions/{session['id']}", headers=headers)

        # No source has season 2, so the next episode is named but not playable.
        session = await start_episode(app, source["id"], files[episodes[(1, 2)]])
        headers = {"X-Playback-Token": session["token"]}
        url = f"/api/v1/playback/sessions/{session['id']}/next-episode"
        missing = (await app.client.get(url, headers=headers)).json()
        assert missing["label"] == "S2 E1"
        assert not missing["available"] and missing["source_id"] is None
        assert (await app.client.get(url)).status_code == 404  # the token is still required


async def test_movie_sessions_have_no_next_episode(harness: Harness) -> None:
    torrent = craft_torrent(multi_file_info([[b"The.Matrix.1999.mkv"]]))
    async with harness() as app:
        media_id = (
            await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
        ).json()["id"]
        source = (
            await app.client.post(
                "/api/v1/sources/import/torrent",
                content=torrent,
                params={"rights_confirmed": "true", "media_id": media_id},
                headers=TORRENT,
            )
        ).json()
        session = await start_episode(app, source["id"], 0)
        response = await app.client.get(
            f"/api/v1/playback/sessions/{session['id']}/next-episode",
            headers={"X-Playback-Token": session["token"]},
        )
        assert response.status_code == 200 and response.json() is None


async def test_countdown_preference(harness: Harness) -> None:
    async with harness() as app:
        settings = (await app.client.get("/api/v1/settings")).json()
        assert settings["next_episode_countdown_seconds"] == 10
        assert settings["conversion"]["enabled"] is True
        changed = await app.client.patch(
            "/api/v1/settings", json={"next_episode_countdown_seconds": 0}
        )
        assert changed.json()["next_episode_countdown_seconds"] == 0
        bad = await app.client.patch(
            "/api/v1/settings", json={"next_episode_countdown_seconds": 600}
        )
        assert bad.status_code == 422
