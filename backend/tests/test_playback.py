"""Playback against a real libtorrent swarm on loopback, with a real FFmpeg-made MP4.

They show that playback starts before the download completes, ranges are served
correctly, seeks move piece priorities, and stalls recover.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import PlaybackSession
from app.torrent.engine import TorrentHandle, TorrentInput
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine
from tests.conftest import Harness, Running
from tests.media_fixtures import make_clip
from tests.torrent_fixtures import Fixture, LocalSeeder, build_fixture, build_single_file

TORRENT = {"content-type": "application/x-bittorrent"}


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("media") / "seed" / "Test.Clip.2019.mp4")


@pytest.fixture
def fixture(clip: Path) -> Fixture:
    return build_single_file(clip.parent, clip)


@pytest.fixture
def seeder(fixture: Fixture) -> Iterator[LocalSeeder]:
    instance = LocalSeeder(fixture, upload_kib=2048)
    yield instance
    instance.close()


async def eventually(condition: Callable[[], bool], seconds: float = 3.0) -> None:
    """libtorrent applies priority changes asynchronously, so state settles shortly after."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the expected torrent state never settled"
        await asyncio.sleep(0.05)


class SwarmEngine(LibtorrentEngine):
    """The real adapter, dialling the local seeder whenever a torrent is added."""

    def __init__(self, port: int) -> None:
        super().__init__(EngineOptions("127.0.0.1", 0, 2, 1024 * 1024, 0, 0, False, False, False))
        self.port = port
        self.handles: list[TorrentHandle] = []

    async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
        handle = await super().add_torrent(source)
        self.connect_peer(handle, "127.0.0.1", self.port)
        self.handles.append(handle)
        return handle

    def priorities(self, key: str) -> list[int]:
        return list(self._handles[key].get_piece_priorities())

    def have(self, key: str) -> list[bool]:
        native = self._handles[key]
        return [bool(native.have_piece(p)) for p in range(native.torrent_file().num_pieces())]


class Player:
    def __init__(self, app: Running, engine: SwarmEngine, body: dict[str, Any]) -> None:
        self.app = app
        self.engine = engine
        self.body = body
        self.id: str = body["id"]
        self.token: str = body["token"]

    @property
    def client(self) -> httpx.AsyncClient:
        return self.app.client

    async def status(self) -> dict[str, Any]:
        response = await self.client.get(
            f"/api/v1/playback/sessions/{self.id}", headers={"X-Playback-Token": self.token}
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def wait_for(self, *states: str, timeout: float = 30) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            body = await self.status()
            if body["status"] in states:
                return body
            assert time.monotonic() < deadline, f"stuck in {body['status']}: {body['message']}"
            await asyncio.sleep(0.1)

    async def get(
        self, headers: dict[str, str] | None = None, method: str = "GET"
    ) -> httpx.Response:
        return await self.client.request(
            method, self.body["stream_url"], headers=headers or {}, timeout=60
        )


@pytest.fixture
def start_player(harness: Harness, fixture: Fixture, seeder: LocalSeeder) -> Callable[..., Any]:
    @asynccontextmanager
    async def begin(**overrides: Any) -> AsyncIterator[Player]:
        engines: list[SwarmEngine] = []

        def factory(_: Settings) -> SwarmEngine:
            engines.append(SwarmEngine(seeder.port))
            return engines[-1]

        settings = {
            "playback_startup_buffer_seconds": 3,
            "playback_forward_buffer_seconds": 10,
            "playback_backward_buffer_seconds": 2,
            "playback_read_timeout_seconds": 20,
            **overrides,
        }
        async with harness(engine_factory=factory, **settings) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            imported = await app.client.post(
                "/api/v1/sources/import/torrent",
                content=fixture.torrent,
                params={"rights_confirmed": "true", "media_id": media.json()["id"]},
                headers=TORRENT,
            )
            source = (await app.client.get(f"/api/v1/sources/{imported.json()['id']}")).json()
            response = await app.client.post(
                "/api/v1/playback/sessions",
                json={"source_id": source["id"], "file_index": source["files"][0]["index"]},
            )
            assert response.status_code == 201, response.text
            yield Player(app, engines[0], response.json())

    return begin


async def test_playback_starts_before_the_download_completes(start_player: Any, clip: Path) -> None:
    async with start_player() as player:
        ready = await player.wait_for("ready")
        size = clip.stat().st_size
        assert ready["size_bytes"] == size
        assert ready["network"]["downloaded_bytes"] < size * 0.7
        assert ready["buffer"]["startup_progress"] == 1.0

        response = await player.get({"Range": "bytes=0-65535"})
        assert response.status_code == 206
        assert response.content == clip.read_bytes()[:65536]
        status = await player.status()
        assert status["network"]["downloaded_bytes"] < size


async def test_range_semantics(start_player: Any, clip: Path) -> None:
    data = clip.read_bytes()
    size = len(data)
    async with start_player() as player:
        await player.wait_for("ready")

        head = await player.get(method="HEAD")
        assert head.status_code == 200
        assert head.headers["accept-ranges"] == "bytes"
        assert head.headers["content-length"] == str(size)
        assert head.headers["content-type"] == "video/mp4"
        assert head.headers["content-disposition"] == 'inline; filename="media.mp4"'
        assert head.content == b""

        middle = await player.get({"Range": "bytes=1000000-1000999"})
        assert middle.status_code == 206
        assert middle.headers["content-range"] == f"bytes 1000000-1000999/{size}"
        assert middle.headers["content-length"] == "1000"
        assert middle.content == data[1000000:1001000]

        suffix = await player.get({"Range": "bytes=-500"})
        assert suffix.content == data[-500:]
        assert suffix.headers["content-range"] == f"bytes {size - 500}-{size - 1}/{size}"

        open_ended = await player.get({"Range": f"bytes={size - 10}-"})
        assert open_ended.content == data[-10:]

        bad = await player.get({"Range": f"bytes={size}-"})
        assert bad.status_code == 416
        assert bad.headers["content-range"] == f"bytes */{size}"

        stale = await player.get({"Range": "bytes=0-9", "If-Range": '"other"'})
        assert stale.status_code == 200  # a stale validator gets the whole file
        assert len(stale.content) == size

        fresh = await player.get({"Range": "bytes=0-9", "If-Range": head.headers["etag"]})
        assert fresh.status_code == 206


async def test_large_ranges_are_shortened(start_player: Any, clip: Path) -> None:
    async with start_player(playback_max_range_mib=1) as player:
        await player.wait_for("ready")
        response = await player.get({"Range": "bytes=0-"})
        assert response.status_code == 206
        assert response.headers["content-range"] == f"bytes 0-1048575/{clip.stat().st_size}"
        assert len(response.content) == 1048576


async def test_seek_is_served_before_the_skipped_gap(
    start_player: Any, seeder: LocalSeeder, clip: Path
) -> None:
    async with start_player() as player:
        await player.wait_for("ready")
        live = player.app.container.playback.live[player.id]
        assert live.window is not None
        initial_last = live.window[1]
        seeder.limit(512)
        size = clip.stat().st_size
        target = int(size * 0.8)
        response = await player.get({"Range": f"bytes={target}-{target + 99_999}"})
        assert response.content == clip.read_bytes()[target : target + 100_000]

        key = player.body["source_id"]
        piece = target // (16 * 1024)
        ahead = range(piece, piece + 20)
        assert live.window is not None
        gap = range(initial_last + 1, live.window[0])  # the new window includes a rewind margin
        assert gap, "the fixture should leave a gap between start and the seek target"

        def settled() -> bool:
            priorities, have = player.engine.priorities(key), player.engine.have(key)
            # Ahead of the new position, each piece is in the window (5 or 6) or wanted
            # by a read (7), or already here: a piece fetched under a deadline drops back to
            # priority 1 once complete. The
            # skipped gap is left to fill in later, at the lowest priority.
            return all(priorities[p] >= 5 or have[p] for p in ahead) and all(
                priorities[p] == 1 or have[p] for p in gap
            )

        await eventually(settled)
        # The seek was answered long before the swarm could have sent the whole gap.
        have = player.engine.have(key)
        assert sum(not have[p] for p in gap) > len(gap) // 2


async def test_seek_endpoint_reprioritizes(start_player: Any) -> None:
    async with start_player() as player:
        await player.wait_for("ready")
        live = player.app.container.playback.live[player.id]
        assert live.window is not None
        initial_last = live.window[1]
        seconds = live.size * 0.9 / live.byte_rate
        response = await player.client.post(
            f"/api/v1/playback/sessions/{player.id}/seek",
            json={"position_seconds": seconds},
            headers={"X-Playback-Token": player.token},
        )
        assert response.status_code == 204
        key = player.body["source_id"]
        piece = live.playhead // (16 * 1024)
        assert live.playhead == int(seconds * live.byte_rate)
        assert live.window is not None
        gap = range(initial_last + 1, live.window[0])
        assert gap, "the seek should land beyond the initial window"

        def settled() -> bool:
            priorities, have = player.engine.priorities(key), player.engine.have(key)
            urgent = all(priorities[p] >= 5 or have[p] for p in range(piece, piece + 10))
            return urgent and all(priorities[p] <= 1 for p in gap)

        await eventually(settled)


async def test_underrun_is_reported_then_recovers(
    start_player: Any, seeder: LocalSeeder, clip: Path
) -> None:
    async with start_player(playback_read_timeout_seconds=30) as player:
        await player.wait_for("ready")
        seeder.limit(1)  # about 1 KiB/s: effectively stalled
        size = clip.stat().st_size
        target = int(size * 0.6)
        request = asyncio.create_task(player.get({"Range": f"bytes={target}-{target + 299_999}"}))
        stalled = await player.wait_for("rebuffering", timeout=15)
        assert stalled["message"]
        seeder.limit(0)
        response = await request
        assert response.content == clip.read_bytes()[target : target + 300_000]
        await player.wait_for("ready", timeout=15)


async def test_stalled_first_read_is_a_clear_503(
    start_player: Any, seeder: LocalSeeder, clip: Path
) -> None:
    async with start_player(playback_read_timeout_seconds=1) as player:
        await player.wait_for("ready")
        seeder.limit(1)
        far = int(clip.stat().st_size * 0.9)
        response = await player.get({"Range": f"bytes={far}-"})
        assert response.status_code == 503
        assert response.headers["retry-after"] == "2"
        assert response.json()["error"]["code"] == "stream_stalled"


async def test_unknown_or_wrong_token_is_indistinguishable(start_player: Any) -> None:
    async with start_player() as player:
        wrong = await player.client.get(
            f"/api/v1/playback/sessions/{player.id}/stream", params={"token": "nope"}
        )
        missing = await player.client.get(f"/api/v1/playback/sessions/{player.id}/stream")
        other = await player.client.get(
            "/api/v1/playback/sessions/00000000-0000-4000-8000-000000000000/stream",
            params={"token": player.token},
        )
        assert wrong.status_code == missing.status_code == other.status_code == 404
        assert wrong.json() == other.json()


async def test_progress_persists_marks_watched_and_survives_restart(
    start_player: Any, harness: Harness
) -> None:
    async with start_player() as player:
        headers = {"X-Playback-Token": player.token}
        url = f"/api/v1/playback/sessions/{player.id}/progress"
        early = await player.client.post(
            url, json={"position_seconds": 20, "duration_seconds": 60}, headers=headers
        )
        assert early.json() == {"is_watched": False}
        rail = (await player.client.get("/api/v1/library/continue-watching")).json()
        assert rail[0]["progress"]["position_seconds"] == 20

        # The browser's real duration replaces the metadata estimate.
        status = await player.status()
        assert status["duration_seconds"] == 60

        late = await player.client.post(
            url, json={"position_seconds": 55, "duration_seconds": 60}, headers=headers
        )
        assert late.json() == {"is_watched": True}
        assert (await player.client.get("/api/v1/library/continue-watching")).json() == []


async def test_resume_position_is_offered_on_the_next_session(start_player: Any) -> None:
    async with start_player() as player:
        await player.client.post(
            f"/api/v1/playback/sessions/{player.id}/progress",
            json={"position_seconds": 30, "duration_seconds": 60},
            headers={"X-Playback-Token": player.token},
        )
        again = await player.client.post(
            "/api/v1/playback/sessions",
            json={"source_id": player.body["source_id"], "file_index": 0},
        )
        assert again.status_code == 201
        assert again.json()["resume_position_seconds"] == 30
        # The new session replaced the old one for the same source.
        assert (await player.client.get(player.body["stream_url"])).status_code == 404


async def test_stop_keeps_cache_and_resume_data_by_default(start_player: Any) -> None:
    async with start_player() as player:
        await player.wait_for("ready")
        settings = player.app.container.settings
        source_id = player.body["source_id"]
        response = await player.client.delete(
            f"/api/v1/playback/sessions/{player.id}", headers={"X-Playback-Token": player.token}
        )
        assert response.status_code == 204
        assert any((settings.media_cache_dir / source_id).rglob("*.mp4"))
        assert (settings.torrent_state_dir / f"{source_id}.resume").is_file()
        assert not player.engine.is_active(source_id)
        async with player.app.container.sessions() as session:
            row = await session.get(PlaybackSession, player.id)
            assert row is not None
            assert row.ended_at is not None
            assert row.status == "closed"


async def test_resume_data_avoids_downloading_again(start_player: Any, seeder: LocalSeeder) -> None:
    async with start_player() as player:
        first = await player.wait_for("ready")
        await player.client.delete(
            f"/api/v1/playback/sessions/{player.id}", headers={"X-Playback-Token": player.token}
        )
        seeder.limit(1)  # nothing more will arrive quickly
        again = await player.client.post(
            "/api/v1/playback/sessions",
            json={"source_id": player.body["source_id"], "file_index": 0},
        )
        replay = Player(player.app, player.engine, again.json())
        resumed = await replay.wait_for("ready", timeout=10)
        assert resumed["network"]["downloaded_bytes"] >= first["buffer"]["startup_bytes"]


async def test_stop_and_remove_cache_deletes_only_on_request(start_player: Any) -> None:
    async with start_player() as player:
        await player.wait_for("ready")
        settings = player.app.container.settings
        source_id = player.body["source_id"]
        await player.client.delete(
            f"/api/v1/playback/sessions/{player.id}",
            params={"delete_data": "true"},
            headers={"X-Playback-Token": player.token},
        )
        assert not (settings.media_cache_dir / source_id).exists()
        assert not (settings.torrent_state_dir / f"{source_id}.resume").exists()


async def test_stopping_waits_for_an_open_stream(start_player: Any, seeder: LocalSeeder) -> None:
    async with start_player() as player:
        await player.wait_for("ready")
        live = player.app.container.playback.live[player.id]
        seeder.limit(1)
        # Start just before the first missing byte: the first chunk is ready, so the
        # response begins, and the next read then waits on a piece that won't come.
        available = await player.engine.available_bytes(live.handle, live.file_index, 0, live.size)
        start = max(available - 300_000, 0)
        stream = asyncio.create_task(player.get({"Range": f"bytes={start}-"}))
        deadline = time.monotonic() + 10
        while live.active_streams == 0:
            assert time.monotonic() < deadline, "the stream never opened"
            await asyncio.sleep(0.05)
        await player.client.delete(
            f"/api/v1/playback/sessions/{player.id}", headers={"X-Playback-Token": player.token}
        )
        assert live.active_streams == 0  # closing ended the stream before removing data
        response = await asyncio.wait_for(stream, 10)
        assert len(response.content) < int(response.headers["content-length"])


async def test_source_cannot_be_removed_while_playing(start_player: Any) -> None:
    async with start_player() as player:
        response = await player.client.delete(f"/api/v1/sources/{player.body['source_id']}")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "source_busy"


async def test_idle_sessions_expire(start_player: Any) -> None:
    async with start_player(playback_session_idle_seconds=30) as player:
        manager = player.app.container.playback
        manager.live[player.id].last_activity -= 31
        await manager.sweep()
        assert player.id not in manager.live


async def test_session_limit(start_player: Any, harness: Harness) -> None:
    async with start_player(torrent_max_active_sessions=1) as player:
        manager = player.app.container.playback
        assert len(manager.live) == 1
        # Replacing the same source is fine; it does not count twice.
        again = await player.client.post(
            "/api/v1/playback/sessions",
            json={"source_id": player.body["source_id"], "file_index": 0},
        )
        assert again.status_code == 201
        assert len(manager.live) == 1


async def test_restart_marks_open_sessions_interrupted(start_player: Any, harness: Harness) -> None:
    async with start_player() as player:
        session_id = player.id
        # Simulate a crash: the row stays open because shutdown never ran.
        player.app.container.playback.live.clear()
    async with harness() as app, app.container.sessions() as session:
        row = await session.scalar(select(PlaybackSession).where(PlaybackSession.id == session_id))
        assert row is not None
        assert row.status in {"interrupted", "closed"}
        assert row.ended_at is not None


async def test_formats_needing_conversion_are_refused_when_it_is_off(
    harness: Harness, tmp_path: Path
) -> None:
    from tests.torrent_fixtures import craft_torrent, multi_file_info

    torrent = craft_torrent(multi_file_info([[b"The.Matrix.1999.avi"]]))
    async with harness(transcode_enabled=False) as app:
        media = (
            await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
        ).json()["id"]
        source = (
            await app.client.post(
                "/api/v1/sources/import/torrent",
                content=torrent,
                params={"rights_confirmed": "true", "media_id": media},
                headers=TORRENT,
            )
        ).json()["id"]
        response = await app.client.post(
            "/api/v1/playback/sessions", json={"source_id": source, "file_index": 0}
        )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "transcode_disabled"


async def test_unmatched_and_unready_sources_cannot_play(
    harness: Harness, fixture: Fixture
) -> None:
    async with harness() as app:
        source = (
            await app.client.post(
                "/api/v1/sources/import/torrent",
                content=fixture.torrent,
                params={"rights_confirmed": "true"},
                headers=TORRENT,
            )
        ).json()["id"]
        await app.container.jobs.wait_idle()
        source_body = (await app.client.get(f"/api/v1/sources/{source}")).json()
        if source_body["media_id"] is None:
            response = await app.client.post(
                "/api/v1/playback/sessions", json={"source_id": source, "file_index": 0}
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "source_unmatched"

        magnet = (
            await app.client.post(
                "/api/v1/sources/import/magnet",
                json={"magnet_uri": f"magnet:?xt=urn:btih:{'d' * 40}", "rights_confirmed": True},
            )
        ).json()["id"]
        response = await app.client.post(
            "/api/v1/playback/sessions", json={"source_id": magnet, "file_index": 0}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "source_not_ready"


_ = Running


async def test_concurrent_progress_reports_do_not_collide(start_player: Any) -> None:
    """A pause and a page close can report at the same moment."""
    async with start_player() as player:
        url = f"/api/v1/playback/sessions/{player.id}/progress"
        headers = {"X-Playback-Token": player.token}
        responses = await asyncio.gather(
            *(
                player.client.post(
                    url, json={"position_seconds": 10 + i, "duration_seconds": 60}, headers=headers
                )
                for i in range(8)
            )
        )
        assert {r.status_code for r in responses} == {200}
        rail = (await player.client.get("/api/v1/library/continue-watching")).json()
        assert len(rail) == 1


async def test_mp4_with_index_at_the_end_starts_only_once_the_index_arrives(
    harness: Harness, tmp_path: Path
) -> None:
    clip = make_clip(tmp_path / "seed" / "Index.At.End.mp4", seconds=30, faststart=False)
    data = clip.read_bytes()
    assert data.find(b"moov") > data.find(b"mdat")  # really laid out that way
    fixture = build_single_file(clip.parent, clip)
    seeder = LocalSeeder(fixture, upload_kib=2048)
    engines: list[SwarmEngine] = []

    def factory(_: Settings) -> SwarmEngine:
        engines.append(SwarmEngine(seeder.port))
        return engines[-1]

    try:
        async with harness(engine_factory=factory, playback_startup_buffer_seconds=2) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            source = (
                await app.client.post(
                    "/api/v1/sources/import/torrent",
                    content=fixture.torrent,
                    params={"rights_confirmed": "true", "media_id": media.json()["id"]},
                    headers=TORRENT,
                )
            ).json()["id"]
            body = (
                await app.client.post(
                    "/api/v1/playback/sessions", json={"source_id": source, "file_index": 0}
                )
            ).json()
            player = Player(app, engines[0], body)
            await player.wait_for("ready")
            live = app.container.playback.live[player.id]
            assert live.index is not None and not live.index.at_start
            index = await player.get({"Range": f"bytes={live.index.start}-"})
            assert index.content[4:8] == b"moov"
            assert index.content == data[live.index.start :]
    finally:
        seeder.close()


def open_files() -> int:
    return len(os.listdir("/proc/self/fd"))


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc")
async def test_long_session_with_many_seeks_leaks_nothing(start_player: Any, clip: Path) -> None:
    """A soak: hundreds of range reads and seeks, then repeated stop and start. Open
    files and pending tasks must come back to where they were."""
    rng = random.Random(7)  # noqa: S311  (a reproducible test sequence)
    size = clip.stat().st_size
    async with start_player() as player:
        await player.wait_for("ready")
        await player.get({"Range": "bytes=0-1023"})
        baseline_files = open_files()
        baseline_tasks = len(asyncio.all_tasks())
        for _ in range(300):
            start = rng.randrange(0, size - 1)
            response = await player.get({"Range": f"bytes={start}-{start + 64 * 1024}"})
            assert response.status_code == 206
            assert response.content == clip.read_bytes()[start : start + 64 * 1024 + 1]
            if rng.random() < 0.1:
                await player.client.post(
                    f"/api/v1/playback/sessions/{player.id}/seek",
                    headers={"X-Playback-Token": player.token},
                    json={"position_seconds": rng.uniform(0, 55)},
                )
        await asyncio.sleep(0.5)
        assert open_files() <= baseline_files + 4
        assert len(asyncio.all_tasks()) <= baseline_tasks + 2

        # Stop and start the same source again and again.
        source_id, file_index = player.body["source_id"], 0
        for _ in range(5):
            await player.client.delete(
                f"/api/v1/playback/sessions/{player.id}", headers={"X-Playback-Token": player.token}
            )
            response = await player.client.post(
                "/api/v1/playback/sessions",
                json={"source_id": source_id, "file_index": file_index},
            )
            assert response.status_code == 201
            player.id, player.token = response.json()["id"], response.json()["token"]
            player.body = response.json()
            await player.wait_for("ready")
        await asyncio.sleep(0.5)
        assert open_files() <= baseline_files + 4
        assert len(player.app.container.playback.live) == 1


async def test_playback_and_a_background_download_share_one_torrent(
    harness: Harness, tmp_path: Path
) -> None:
    """Playing one episode of a pack that is downloading must not stop the rest of the
    pack, and stopping playback must leave the download running."""
    pack = build_fixture(tmp_path / "seed")
    seeder = LocalSeeder(pack, upload_kib=256)
    engines: list[SwarmEngine] = []

    def factory(_: Settings) -> SwarmEngine:
        engines.append(SwarmEngine(seeder.port))
        return engines[-1]

    try:
        async with harness(
            engine_factory=factory,
            playback_startup_buffer_seconds=1,
            playback_forward_buffer_seconds=5,
            playback_backward_buffer_seconds=1,
        ) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            imported = await app.client.post(
                "/api/v1/sources/import/torrent",
                content=pack.torrent,
                params={"rights_confirmed": "true", "media_id": media.json()["id"]},
                headers=TORRENT,
            )
            source_id = imported.json()["id"]
            source = (await app.client.get(f"/api/v1/sources/{source_id}")).json()
            videos = sorted(f["index"] for f in source["files"] if f["media_kind"] == "video")
            assert len(videos) == 2
            engine = engines[0]

            def wanted() -> set[int]:
                priorities = engine._handles[source_id].get_file_priorities()
                return {index for index, value in enumerate(priorities) if value > 0}

            started = await app.client.post(f"/api/v1/sources/{source_id}/download")
            assert started.status_code == 202, started.text
            assert set(videos) <= wanted()

            response = await app.client.post(
                "/api/v1/playback/sessions", json={"source_id": source_id, "file_index": videos[0]}
            )
            assert response.status_code == 201, response.text
            player = Player(app, engine, response.json())
            await player.wait_for("ready")
            # Both videos stay selected, and the other one's pieces stay wanted.
            assert set(videos) <= wanted()
            other = await engine.file_geometry(TorrentHandle(source_id), videos[1])
            pieces = engine.priorities(source_id)
            assert all(pieces[p] > 0 for p in range(other.first_piece, other.last_piece + 1))

            # Removing the source while it plays is refused, download or not.
            busy = await app.client.delete(f"/api/v1/sources/{source_id}")
            assert busy.status_code == 409

            stopped = await app.client.delete(
                f"/api/v1/playback/sessions/{player.id}",
                headers={"X-Playback-Token": player.token},
            )
            assert stopped.status_code == 204
            assert engine.is_active(source_id)
            assert app.container.sources.is_downloading(source_id)
            await eventually(lambda: set(videos) <= wanted())

            await app.client.delete(f"/api/v1/sources/{source_id}/download")
            assert not engine.is_active(source_id)
    finally:
        seeder.close()


async def test_stopping_a_download_while_playing_keeps_playback(
    harness: Harness, tmp_path: Path
) -> None:
    pack = build_fixture(tmp_path / "seed")
    seeder = LocalSeeder(pack, upload_kib=256)
    engines: list[SwarmEngine] = []

    def factory(_: Settings) -> SwarmEngine:
        engines.append(SwarmEngine(seeder.port))
        return engines[-1]

    try:
        async with harness(
            engine_factory=factory,
            playback_startup_buffer_seconds=1,
            playback_forward_buffer_seconds=5,
            playback_backward_buffer_seconds=1,
        ) as app:
            media = await app.client.post(
                "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
            )
            imported = await app.client.post(
                "/api/v1/sources/import/torrent",
                content=pack.torrent,
                params={"rights_confirmed": "true", "media_id": media.json()["id"]},
                headers=TORRENT,
            )
            source_id = imported.json()["id"]
            source = (await app.client.get(f"/api/v1/sources/{source_id}")).json()
            videos = sorted(f["index"] for f in source["files"] if f["media_kind"] == "video")
            engine = engines[0]
            response = await app.client.post(
                "/api/v1/playback/sessions", json={"source_id": source_id, "file_index": videos[0]}
            )
            player = Player(app, engine, response.json())
            await app.client.post(f"/api/v1/sources/{source_id}/download")
            assert videos[1] in {
                i for i, v in enumerate(engine._handles[source_id].get_file_priorities()) if v > 0
            }
            await app.client.delete(f"/api/v1/sources/{source_id}/download")
            assert engine.is_active(source_id), "playback still holds the torrent"
            priorities = engine._handles[source_id].get_file_priorities()
            assert priorities[videos[0]] > 0 and priorities[videos[1]] == 0
            await player.wait_for("ready")
    finally:
        seeder.close()
