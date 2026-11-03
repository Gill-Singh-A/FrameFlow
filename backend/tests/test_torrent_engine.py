"""Real libtorrent sessions on loopback. This is the Phase 2 exit criterion."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path

import pytest

from app.torrent.engine import MetadataTimeoutError, TorrentEngineError, TorrentHandle, TorrentInput
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine
from app.torrent.parser import parse_torrent
from app.torrent.validation import TorrentLimits
from tests.torrent_fixtures import VIDEO_SIZE, Fixture, LocalSeeder, build_fixture

LIMITS = TorrentLimits(1024 * 1024, 100, 10**12, 512)


@pytest.fixture
def fixture(tmp_path: Path) -> Fixture:
    return build_fixture(tmp_path / "seed")


@pytest.fixture
def seeder(fixture: Fixture) -> Iterator[LocalSeeder]:
    instance = LocalSeeder(fixture)
    yield instance
    instance.close()


@pytest.fixture
async def engine() -> AsyncIterator[LibtorrentEngine]:
    instance = LibtorrentEngine(
        EngineOptions(
            listen_host="127.0.0.1",
            listen_port=0,
            max_active=2,
            max_metadata_bytes=1024 * 1024,
            download_limit_kib=0,
            upload_limit_kib=0,
            enable_dht=False,
            enable_pex=False,
            enable_lsd=False,
        )
    )
    yield instance
    await instance.close()


async def wait_until(condition: Callable[[], Awaitable[bool]]) -> None:
    deadline = time.monotonic() + 30
    while not await condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        await asyncio.sleep(0.05)


async def test_session_starts_only_on_first_use(engine: LibtorrentEngine) -> None:
    state = await engine.diagnostics()
    assert state.running is False
    assert state.listen_port is None


async def test_magnet_inspection_fetches_metadata_without_payload(
    engine: LibtorrentEngine, fixture: Fixture, seeder: LocalSeeder, tmp_path: Path
) -> None:
    save = tmp_path / "cache"
    handle = await engine.add_torrent(TorrentInput("a", save, magnet_uri=fixture.magnet))
    engine.connect_peer(handle, "127.0.0.1", seeder.port)
    info = await engine.inspect_torrent(handle, 20)

    parsed = parse_torrent(info.torrent_bytes, LIMITS)
    assert parsed.info_hash == fixture.info_hash
    assert parsed.file_count == 5

    await asyncio.sleep(0.5)
    status = await engine.get_status(handle)
    assert status.total_done_bytes == 0
    assert seeder.uploaded == 0
    assert not [p for p in save.rglob("*") if p.is_file()]


async def test_selected_file_downloads_alone_and_verifies(
    engine: LibtorrentEngine, fixture: Fixture, seeder: LocalSeeder, tmp_path: Path
) -> None:
    save = tmp_path / "cache"
    handle = await engine.add_torrent(TorrentInput("a", save, torrent_bytes=fixture.torrent))
    parsed = parse_torrent(fixture.torrent, LIMITS)
    target = next(f for f in parsed.files if f.path.endswith(".mkv"))
    await engine.select_files(handle, [target.index])
    engine.connect_peer(handle, "127.0.0.1", seeder.port)

    async def finished() -> bool:
        return (await engine.get_status(handle)).state == "seeding" or (
            (await engine.get_status(handle)).total_done_bytes >= VIDEO_SIZE
        )

    await wait_until(finished)
    status = await engine.get_status(handle)
    assert VIDEO_SIZE <= status.total_done_bytes < VIDEO_SIZE * 1.1  # boundary pieces only

    original = fixture.root / target.path
    copy = save / target.path

    async def written() -> bool:
        return copy.is_file() and copy.stat().st_size == VIDEO_SIZE

    await wait_until(written)
    assert (
        hashlib.sha256(copy.read_bytes()).digest() == hashlib.sha256(original.read_bytes()).digest()
    )
    other = save / parsed.name / "bonus.mp4"
    assert not other.exists() or other.stat().st_size < VIDEO_SIZE


async def test_no_peers_times_out(engine: LibtorrentEngine, tmp_path: Path) -> None:
    uri = f"magnet:?xt=urn:btih:{'c' * 40}"
    handle = await engine.add_torrent(TorrentInput("a", tmp_path, magnet_uri=uri))
    with pytest.raises(MetadataTimeoutError):
        await engine.inspect_torrent(handle, 0.3)


async def test_pause_resume_and_remove(
    engine: LibtorrentEngine, fixture: Fixture, tmp_path: Path
) -> None:
    handle = await engine.add_torrent(
        TorrentInput("a", tmp_path / "c", torrent_bytes=fixture.torrent)
    )
    await engine.pause(handle)
    assert (await engine.get_status(handle)).paused is True
    await engine.resume(handle)
    assert (await engine.get_status(handle)).paused is False
    await engine.remove(handle)
    assert engine.is_active("a") is False
    with pytest.raises(TorrentEngineError) as caught:
        await engine.get_status(handle)
    assert caught.value.code == "torrent_not_active"


async def test_session_limit_is_enforced(engine: LibtorrentEngine, tmp_path: Path) -> None:
    for number, char in enumerate("abc"):
        uri = f"magnet:?xt=urn:btih:{char * 40}"
        if number < 2:
            await engine.add_torrent(TorrentInput(char, tmp_path / char, magnet_uri=uri))
        else:
            with pytest.raises(TorrentEngineError) as caught:
                await engine.add_torrent(TorrentInput(char, tmp_path / char, magnet_uri=uri))
            assert caught.value.code == "torrent_sessions_full"


async def test_adding_the_same_key_twice_is_one_torrent(
    engine: LibtorrentEngine, tmp_path: Path
) -> None:
    source = TorrentInput("a", tmp_path, magnet_uri=f"magnet:?xt=urn:btih:{'d' * 40}")
    assert await engine.add_torrent(source) == await engine.add_torrent(source)
    assert (await engine.diagnostics()).active_torrents == 1


async def test_invalid_file_index_is_refused(
    engine: LibtorrentEngine, fixture: Fixture, tmp_path: Path
) -> None:
    handle = await engine.add_torrent(TorrentInput("a", tmp_path, torrent_bytes=fixture.torrent))
    with pytest.raises(TorrentEngineError) as caught:
        await engine.select_files(handle, [999])
    assert caught.value.code == "invalid_file_index"


async def test_engine_calls_do_not_block_the_event_loop(
    engine: LibtorrentEngine, tmp_path: Path
) -> None:
    uri = f"magnet:?xt=urn:btih:{'e' * 40}"
    handle = await engine.add_torrent(TorrentInput("a", tmp_path, magnet_uri=uri))
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    with pytest.raises(MetadataTimeoutError):
        await engine.inspect_torrent(handle, 0.5)
    task.cancel()
    assert ticks > 10


async def test_unknown_handle_is_refused(engine: LibtorrentEngine) -> None:
    with pytest.raises(TorrentEngineError):
        await engine.get_status(TorrentHandle("nope"))
