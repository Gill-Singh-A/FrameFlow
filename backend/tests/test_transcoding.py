"""Conversion to HLS, read from a real local swarm through the loopback gateway."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from tests.conftest import Harness, Running
from tests.media_fixtures import make_legacy_clip
from tests.test_playback import Player, SwarmEngine
from tests.torrent_fixtures import (
    Fixture,
    LocalSeeder,
    build_single_file,
    craft_torrent,
    multi_file_info,
)

TORRENT = {"content-type": "application/x-bittorrent"}


@pytest.fixture(scope="module")
def legacy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_legacy_clip(tmp_path_factory.mktemp("legacy") / "Reel.2021.mkv")


@pytest.fixture
def fixture(legacy: Path) -> Fixture:
    return build_single_file(legacy.parent, legacy)


@pytest.fixture
def seeder(fixture: Fixture) -> Iterator[LocalSeeder]:
    instance = LocalSeeder(fixture, upload_kib=4096)
    yield instance
    instance.close()


class Converter(Player):
    def h(self) -> dict[str, str]:
        return {"X-Playback-Token": self.token}

    async def wait_delivery(self, *states: str, timeout: float = 40) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            body = await self.status()
            if body["delivery"]["state"] in states:
                return body
            assert time.monotonic() < deadline, body["delivery"]
            await asyncio.sleep(0.2)

    async def fetch(self, path: str) -> httpx.Response:
        base = f"/api/v1/playback/sessions/{self.id}/"
        return await self.client.get(base + path, headers=self.h(), timeout=120)


@pytest.fixture
def start(harness: Harness, fixture: Fixture, seeder: LocalSeeder) -> Callable[..., Any]:
    @asynccontextmanager
    async def begin(**body: Any) -> AsyncIterator[Converter]:
        def factory(_: Settings) -> SwarmEngine:
            return SwarmEngine(seeder.port)

        settings = {
            "playback_startup_buffer_seconds": 3,
            "playback_forward_buffer_seconds": 10,
            "transcode_preset": "ultrafast",
            "transcode_ahead_seconds": 30,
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
                json={"source_id": source["id"], "file_index": 0, **body},
            )
            assert response.status_code == 201, response.text
            yield Converter(app, SwarmEngine(0), response.json())

    return begin


def probe_segment(path: Path) -> dict[str, str]:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None
    entries = "stream=codec_name,height:format=start_time"
    arguments = [ffprobe, "-v", "error", "-show_entries", entries, "-of", "flat", str(path)]
    output = subprocess.run(  # noqa: S603  (fixed argument list)
        arguments, capture_output=True, text=True, check=True
    ).stdout
    pairs = (line.split("=", 1) for line in output.strip().splitlines())
    return {key: value.strip('"') for key, value in pairs}


async def test_unplayable_codec_is_described_and_converted(start: Any, tmp_path: Path) -> None:
    async with start() as player:
        await player.wait_for("ready")
        tracks: dict[str, Any] = {}
        for _ in range(100):
            tracks = (await player.fetch("tracks")).json()
            if tracks["probe"] == "ready":
                break
            await asyncio.sleep(0.1)
        # Direct play is impossible, and the reason names the codec.
        assert tracks["direct_play"]["mime"] is None
        assert "MPEG-4 Part 2" in tracks["direct_play"]["reason"]
        assert [q["id"] for q in tracks["qualities"]] == ["480p"]  # 360p source: no upscaling
        assert tracks["audio_switching"] == "conversion"
        embedded = next(t for t in tracks["subtitles"] if t["kind"] == "embedded")
        assert embedded["available"] and embedded["requires_conversion"]

        changed = await player.client.post(
            f"/api/v1/playback/sessions/{player.id}/delivery",
            headers=player.h(),
            json={"mode": "hls"},
        )
        assert changed.status_code == 200, changed.text
        body = await player.wait_delivery("ready")
        assert body["delivery"]["profile"] == "480p"

        master = await player.client.get(body["delivery"]["playlist_url"])
        assert master.status_code == 200
        assert "media.m3u8" in master.text and 'CODECS="avc1' in master.text
        media = (await player.fetch(f"media.m3u8?g={body['delivery']['generation']}")).text
        segments = [line for line in media.splitlines() if line.startswith("segments/")]
        assert len(segments) == 7  # 40 s in 6 s segments
        assert media.rstrip().endswith("#EXT-X-ENDLIST")

        first = await player.client.get(
            f"/api/v1/playback/sessions/{player.id}/{segments[0]}", timeout=120
        )
        assert first.status_code == 200, first.text
        saved = tmp_path / "first.ts"
        saved.write_bytes(first.content)
        info = probe_segment(saved)
        assert info["streams.stream.0.codec_name"] == "h264"
        assert info["streams.stream.1.codec_name"] == "aac"

        # A seek far ahead restarts conversion there, on the same time grid.
        late = await player.client.get(
            f"/api/v1/playback/sessions/{player.id}/{segments[5]}", timeout=120
        )
        assert late.status_code == 200
        saved.write_bytes(late.content)
        assert abs(float(probe_segment(saved)["format.start_time"]) - 30) < 0.5
        status = (await player.status())["delivery"]
        assert status["converted_until_seconds"] >= 36

        # Cues from the embedded subtitle arrive from the conversion runs.
        vtt = (await player.fetch("subtitles/embedded/0.vtt")).text
        assert vtt.startswith("WEBVTT")
        assert "Opening line" in vtt and "Closing line" in vtt


async def test_audio_change_starts_a_new_generation(start: Any) -> None:
    async with start(delivery="hls", profile="480p") as player:
        body = await player.wait_delivery("ready")
        old = body["delivery"]["generation"]
        changed = await player.client.post(
            f"/api/v1/playback/sessions/{player.id}/delivery",
            headers=player.h(),
            json={"mode": "hls", "audio_stream": 1},
        )
        body = changed.json()
        assert body["delivery"]["generation"] == old + 1
        assert body["delivery"]["audio_stream"] == 1
        # Segments from the old playlist are refused, so the player reloads.
        stale = await player.fetch(f"segments/g{old}-00000.ts")
        assert stale.status_code == 410
        fresh = await player.fetch(f"segments/g{old + 1}-00000.ts")
        assert fresh.status_code == 200

        bad = await player.client.post(
            f"/api/v1/playback/sessions/{player.id}/delivery",
            headers=player.h(),
            json={"mode": "hls", "audio_stream": 5},
        )
        assert bad.status_code == 422


async def test_segment_names_and_tokens_are_strict(start: Any) -> None:
    async with start(delivery="hls") as player:
        await player.wait_delivery("ready")
        for name in ["../app.db", "g1-0.ts", "g1-00000.ts.tmp", "run-g1-00000.m3u8"]:
            response = await player.fetch(f"segments/{name}")
            assert response.status_code in {404, 422}, name
        beyond = await player.fetch("segments/g1-00099.ts")
        assert beyond.status_code == 422
        anonymous = await player.client.get(
            f"/api/v1/playback/sessions/{player.id}/segments/g1-00000.ts"
        )
        assert anonymous.status_code == 404


async def test_stopping_kills_conversion_and_removes_segments(
    start: Any, make_settings: Callable[..., Settings]
) -> None:
    async with start(delivery="hls") as player:
        await player.wait_delivery("ready")
        assert (await player.fetch("segments/g1-00000.ts")).status_code == 200
        live = player.app.container.playback.live[player.id]
        transcoder = live.transcoder
        assert transcoder is not None and transcoder.process is not None
        process = transcoder.process
        directory = transcoder.directory
        assert any(directory.glob("*.ts"))
        stopped = await player.client.delete(
            f"/api/v1/playback/sessions/{player.id}", headers=player.h()
        )
        assert stopped.status_code == 204
        assert process.returncode is not None
        assert not directory.exists()


async def test_container_no_browser_opens_starts_in_conversion(harness: Harness) -> None:
    torrent = craft_torrent(multi_file_info([[b"Reel.2021.avi"]]))
    async with harness() as app:
        await auto_session(app, torrent, expect_mode="hls")


async def test_conversion_limit(harness: Harness) -> None:
    first = craft_torrent(multi_file_info([[b"Reel.2021.avi"]]))
    second = craft_torrent(multi_file_info([[b"Other.2020.avi"]]))
    async with harness(transcode_max_sessions=1) as app:
        await auto_session(app, first, expect_mode="hls")
        media = await app.client.post(
            "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
        )
        source = await app.client.post(
            "/api/v1/sources/import/torrent",
            content=second,
            headers=TORRENT,
            params={"rights_confirmed": "true", "media_id": media.json()["id"]},
        )
        busy = await app.client.post(
            "/api/v1/playback/sessions", json={"source_id": source.json()["id"], "file_index": 0}
        )
        assert busy.status_code == 409
        assert busy.json()["error"]["code"] == "transcode_busy"


async def auto_session(app: Running, torrent: bytes, expect_mode: str) -> dict[str, Any]:
    media = await app.client.post(
        "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
    )
    source = await app.client.post(
        "/api/v1/sources/import/torrent",
        content=torrent,
        headers=TORRENT,
        params={"rights_confirmed": "true", "media_id": media.json()["id"]},
    )
    response = await app.client.post(
        "/api/v1/playback/sessions", json={"source_id": source.json()["id"], "file_index": 0}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    assert body["delivery"]["mode"] == expect_mode
    assert body["delivery"]["state"] == "preparing"  # nothing probed yet, no peers
    assert body["delivery"]["playlist_url"] is None
    return body


async def test_switching_sources_does_not_count_against_the_conversion_limit(
    harness: Harness,
) -> None:
    first = craft_torrent(multi_file_info([[b"Reel.2021.avi"]]))
    second = craft_torrent(multi_file_info([[b"Reel.2021.Remaster.avi"]]))
    async with harness(transcode_max_sessions=1) as app:
        body = await auto_session(app, first, expect_mode="hls")
        media_id = body["media_id"]
        other = await app.client.post(
            "/api/v1/sources/import/torrent",
            content=second,
            headers=TORRENT,
            params={"rights_confirmed": "true", "media_id": media_id},
        )
        switched = await app.client.post(
            f"/api/v1/playback/sessions/{body['id']}/switch-source",
            headers={"X-Playback-Token": body["token"]},
            json={"source_id": other.json()["id"], "file_index": 0, "position_seconds": 12},
        )
        assert switched.status_code == 201, switched.text
        assert switched.json()["delivery"]["mode"] == "hls"
