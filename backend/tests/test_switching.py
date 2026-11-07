"""Source switching and track discovery against a real local swarm."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.torrent.engine import TorrentHandle, TorrentInput
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine
from tests.conftest import Harness, Running
from tests.media_fixtures import SRT, make_clip, make_tracks_clip
from tests.test_playback import Player
from tests.torrent_fixtures import Fixture, LocalSeeder, build_pack

TORRENT = {"content-type": "application/x-bittorrent"}


class MultiSwarmEngine(LibtorrentEngine):
    """Dials whichever local seeders are registered for a torrent's info hash."""

    def __init__(self, seeders: dict[str, LocalSeeder]) -> None:
        super().__init__(EngineOptions("127.0.0.1", 0, 3, 1024 * 1024, 0, 0, False, False, False))
        self.seeders = seeders

    async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
        handle = await super().add_torrent(source)
        native = self._handles[source.key]
        seeder = self.seeders.get(str(native.info_hashes().v1))
        if seeder is not None:
            self.connect_peer(handle, "127.0.0.1", seeder.port)
        return handle


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("switch") / "clip.mp4", seconds=60)


@pytest.fixture
def packs(clip: Path, tmp_path: Path) -> Iterator[tuple[Fixture, Fixture, Fixture]]:
    data = clip.read_bytes()
    # The same film in two torrents with different layouts, so different info hashes.
    first = build_pack(tmp_path / "a", {"Reel.A/Reel.2021.mp4": data}, piece_size=16 * 1024)
    second = build_pack(
        tmp_path / "b",
        {"Reel.B/Reel.2021.mp4": data, "Reel.B/Reel.2021.en.srt": SRT.encode()},
        piece_size=32 * 1024,
    )
    # A third with nobody seeding it.
    orphan = build_pack(tmp_path / "c", {"Reel.C/Reel.2021.mp4": data}, piece_size=64 * 1024)
    yield first, second, orphan


@pytest.fixture
def seeders(packs: tuple[Fixture, Fixture, Fixture]) -> Iterator[dict[str, LocalSeeder]]:
    first, second, _ = packs
    running = {f.info_hash: LocalSeeder(f, upload_kib=4096) for f in (first, second)}
    yield running
    for seeder in running.values():
        seeder.close()


async def import_torrent(app: Running, fixture: Fixture, media_id: str) -> dict[str, Any]:
    response = await app.client.post(
        "/api/v1/sources/import/torrent",
        content=fixture.torrent,
        params={"rights_confirmed": "true", "media_id": media_id},
        headers=TORRENT,
    )
    body: dict[str, Any] = (await app.client.get(f"/api/v1/sources/{response.json()['id']}")).json()
    return body


def video(source: dict[str, Any]) -> int:
    index: int = next(f["index"] for f in source["files"] if f["media_kind"] == "video")
    return index


@pytest.fixture
def stage(
    harness: Harness, packs: tuple[Fixture, Fixture, Fixture], seeders: dict[str, LocalSeeder]
) -> Callable[..., Any]:
    @asynccontextmanager
    async def begin(**overrides: Any) -> AsyncIterator[tuple[Running, list[dict[str, Any]], str]]:
        def factory(_: Settings) -> MultiSwarmEngine:
            return MultiSwarmEngine(seeders)

        settings = {
            "playback_startup_buffer_seconds": 3,
            "playback_forward_buffer_seconds": 10,
            "torrent_max_active_sessions": 3,
            **overrides,
        }
        async with harness(engine_factory=factory, **settings) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            media_id = media.json()["id"]
            sources = [await import_torrent(app, f, media_id) for f in packs]
            yield app, sources, media_id

    return begin


async def start(app: Running, source: dict[str, Any], **extra: Any) -> Player:
    response = await app.client.post(
        "/api/v1/playback/sessions",
        json={"source_id": source["id"], "file_index": video(source), **extra},
    )
    assert response.status_code == 201, response.text
    return Player(app, None, response.json())  # type: ignore[arg-type]


async def test_switch_opens_the_new_source_at_the_same_moment_while_the_old_plays(
    stage: Any, clip: Path
) -> None:
    data = clip.read_bytes()
    async with stage() as (app, (first, second, _), _media):
        old = await start(app, first)
        await old.wait_for("ready")
        headers = {"X-Playback-Token": old.token}
        await app.client.post(
            f"/api/v1/playback/sessions/{old.id}/progress",
            json={"position_seconds": 30, "duration_seconds": 60},
            headers=headers,
        )
        response = await app.client.post(
            f"/api/v1/playback/sessions/{old.id}/switch-source",
            json={"source_id": second["id"], "file_index": video(second), "position_seconds": 30},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        new = Player(app, None, response.json())  # type: ignore[arg-type]
        assert new.body["resume_position_seconds"] == 30
        assert new.body["source_id"] == second["id"]

        # The old session keeps serving while the new one buffers.
        assert (await old.get({"Range": "bytes=0-999"})).content == data[:1000]
        ready = await new.wait_for("ready")
        live = app.container.playback.live[new.id]
        assert live.playhead == pytest.approx(30 * live.byte_rate, rel=0.01)
        assert ready["buffer"]["startup_progress"] == 1.0

        # The player then stops the old one; the new one carries on.
        await app.client.delete(f"/api/v1/playback/sessions/{old.id}", headers=headers)
        middle = live.playhead
        response = await new.get({"Range": f"bytes={middle}-{middle + 9_999}"})
        assert response.content == data[middle : middle + 10_000]


async def test_switch_is_refused_for_other_titles_and_the_same_source(stage: Any) -> None:
    async with stage() as (app, (first, second, _), _media):
        old = await start(app, first)
        headers = {"X-Playback-Token": old.token}
        url = f"/api/v1/playback/sessions/{old.id}/switch-source"
        same = await app.client.post(
            url,
            json={"source_id": first["id"], "file_index": video(first), "position_seconds": 1},
            headers=headers,
        )
        assert same.status_code == 409

        other = await app.client.post(
            "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/604"}
        )
        await app.client.post(
            f"/api/v1/sources/{second['id']}/attach",
            json={"media_id": other.json()["id"]},
        )
        mismatch = await app.client.post(
            url,
            json={"source_id": second["id"], "file_index": video(second), "position_seconds": 1},
            headers=headers,
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "switch_mismatch"
        wrong = await app.client.post(
            url,
            json={"source_id": second["id"], "file_index": video(second), "position_seconds": 1},
            headers={"X-Playback-Token": "nope"},
        )
        assert wrong.status_code == 404


async def test_a_failed_switch_leaves_the_old_session_playing(stage: Any, clip: Path) -> None:
    async with stage(playback_startup_timeout_seconds=2) as (app, (first, _, orphan), _media):
        old = await start(app, first)
        await old.wait_for("ready")
        response = await app.client.post(
            f"/api/v1/playback/sessions/{old.id}/switch-source",
            json={"source_id": orphan["id"], "file_index": video(orphan), "position_seconds": 20},
            headers={"X-Playback-Token": old.token},
        )
        new = Player(app, None, response.json())  # type: ignore[arg-type]
        failed = await new.wait_for("unavailable", timeout=15)
        assert "No peers" in failed["message"]
        await app.client.delete(
            f"/api/v1/playback/sessions/{new.id}", headers={"X-Playback-Token": new.token}
        )
        assert (await old.status())["status"] == "ready"
        response = await old.get({"Range": "bytes=0-99"})
        assert response.content == clip.read_bytes()[:100]

        health = (await app.client.get(f"/api/v1/sources/{orphan['id']}")).json()["health"]
        assert health["last_status"] == "closed"
        assert health["peers"] == 0
        assert "No peers" in (health["message"] or "")


async def test_tracks_and_external_subtitles(stage: Any) -> None:
    async with stage() as (app, (_, second, _), _media):
        player = await start(app, second)
        await player.wait_for("ready")
        headers = {"X-Playback-Token": player.token}
        tracks: dict[str, Any] = {}
        deadline = time.monotonic() + 20
        while tracks.get("probe") != "ready":
            assert time.monotonic() < deadline, tracks
            await asyncio.sleep(0.2)
            tracks = (
                await app.client.get(
                    f"/api/v1/playback/sessions/{player.id}/tracks", headers=headers
                )
            ).json()
        assert tracks["duration_seconds"] == pytest.approx(60, abs=0.5)
        assert tracks["video"]["codec"] == "h264"
        assert tracks["audio_switching"] == "single"
        (external,) = tracks["subtitles"]
        assert (external["kind"], external["language"], external["available"]) == (
            "external",
            "en",
            True,
        )
        vtt = await app.client.get(external["url"])
        assert vtt.status_code == 200
        assert vtt.headers["content-type"].startswith("text/vtt")
        assert vtt.text.startswith("WEBVTT")
        assert "First line" in vtt.text
        assert "<script>" not in vtt.text
        # The probed duration replaces the metadata estimate for buffer sizing.
        assert (await player.status())["duration_seconds"] == pytest.approx(60, abs=0.5)

        missing = await app.client.get(
            f"/api/v1/playback/sessions/{player.id}/subtitles/000000000000.vtt", headers=headers
        )
        assert missing.status_code == 404


async def test_embedded_tracks_are_offered_through_conversion(
    harness: Harness, tmp_path: Path
) -> None:
    clip = make_tracks_clip(tmp_path / "pack" / "Film.Tracks.mkv")
    fixture = build_pack(tmp_path / "t", {"Film/Film.Tracks.mkv": clip.read_bytes()})
    seeder = LocalSeeder(fixture)
    try:
        async with harness(
            engine_factory=lambda _: MultiSwarmEngine({fixture.info_hash: seeder}),
            playback_startup_buffer_seconds=2,
        ) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            source = await import_torrent(app, fixture, media.json()["id"])
            player = await start(app, source)
            await player.wait_for("ready")
            headers = {"X-Playback-Token": player.token}
            url = f"/api/v1/playback/sessions/{player.id}/tracks"
            deadline = time.monotonic() + 20
            while (tracks := (await app.client.get(url, headers=headers)).json())[
                "probe"
            ] != "ready":
                assert time.monotonic() < deadline
                await asyncio.sleep(0.2)
        assert [a["language"] for a in tracks["audio"]] == ["eng", "fra"]
        assert tracks["audio_switching"] == "conversion"
        (embedded,) = tracks["subtitles"]
        assert embedded["kind"] == "embedded"
        assert embedded["available"] is True
        assert embedded["requires_conversion"] is True
        assert embedded["url"].endswith(f"/subtitles/embedded/0.vtt?token={player.token}")
        # H.264 and AAC in Matroska: the browser decides whether it opens the container.
        assert tracks["direct_play"]["mime"].startswith('video/x-matroska; codecs="avc1.')
        assert tracks["direct_play"]["mime"].endswith(', mp4a.40.2"')
    finally:
        seeder.close()


async def test_start_position_overrides_saved_progress(stage: Any) -> None:
    async with stage() as (app, (first, _, _), _media):
        player = await start(app, first, position_seconds=42)
        assert player.body["resume_position_seconds"] == 42
