from __future__ import annotations

import asyncio
import hashlib
import http.server
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import unquote

import httpx
import libtorrent as lt
import pytest

from app.torrent.engine import TorrentInput
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine
from app.torrent.webseed import (
    FileSpan,
    PiecePlan,
    WebSeedFetcher,
    host_allowed,
    plan_spans,
    seed_url,
)

HOSTS = frozenset({"archive.org"})


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://archive.org/download/x", True),
        ("https://dn711101.ca.archive.org/0/items/x", True),
        ("https://archive.org.evil.example/x", False),
        ("https://evilarchive.org/x", False),
        ("http://169.254.169.254/latest", False),
        ("file:///etc/passwd", False),
        ("ftp://archive.org/x", False),
    ],
)
def test_host_allow_list(url: str, allowed: bool) -> None:
    assert host_allowed(url, HOSTS) is allowed


def test_seed_url_follows_bep19() -> None:
    assert seed_url("https://a.org/d/", "Pack/A B.mp4", False) == "https://a.org/d/Pack/A%20B.mp4"
    assert seed_url("https://a.org/file.mp4", "file.mp4", True) == "https://a.org/file.mp4"
    assert seed_url("https://a.org/d", "Pack/x.mp4", False) == "https://a.org/d/Pack/x.mp4"


def test_plan_spans_splits_a_boundary_piece() -> None:
    files = [("p/a", 0, 100), ("p/b", 100, 50), ("p/c", 150, 10)]
    assert plan_spans(0, 64, 160, files) == (FileSpan("p/a", 0, 64),)
    assert plan_spans(1, 64, 160, files) == (FileSpan("p/a", 64, 36), FileSpan("p/b", 0, 28))
    assert plan_spans(2, 64, 160, files) == (FileSpan("p/b", 28, 22), FileSpan("p/c", 0, 10))


DATA = {"p/a": b"a" * 100, "p/b": b"b" * 50}


def route(
    redirect_to: str | None = None, corrupt: bool = False
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if redirect_to and request.url.host == "archive.org":
            return httpx.Response(302, headers={"location": redirect_to + request.url.path})
        path = unquote(request.url.path).split("/d/", 1)[1]
        first, last = request.headers["range"].removeprefix("bytes=").split("-")
        body = DATA[path][int(first) : int(last) + 1]
        return httpx.Response(206, content=b"x" * len(body) if corrupt else body)

    return handler


def plan(seed: str = "https://archive.org/d/") -> PiecePlan:
    data = DATA["p/a"][64:] + DATA["p/b"][:28]
    spans = (FileSpan("p/a", 64, 36), FileSpan("p/b", 0, 28))
    return PiecePlan(1, hashlib.sha1(data).digest(), spans, (seed,))  # noqa: S324


async def test_fetch_joins_files_and_verifies() -> None:
    fetcher = WebSeedFetcher(httpx.AsyncClient(transport=httpx.MockTransport(route())), HOSTS)
    data = await fetcher.fetch(plan(), single_file=False)
    assert data == DATA["p/a"][64:] + DATA["p/b"][:28]
    assert fetcher.filled == 1


async def test_fetch_follows_redirects_on_allowed_hosts() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(route("https://dn1.us.archive.org")))
    assert await WebSeedFetcher(client, HOSTS).fetch(plan(), single_file=False) is not None


@pytest.mark.parametrize(
    "target", ["https://evil.example", "http://127.0.0.1:8096", "https://archive.org.evil.example"]
)
async def test_fetch_refuses_redirects_off_the_allow_list(target: str) -> None:
    requests: list[str] = []
    handler = route(target)

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url.host))
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(recording))
    assert await WebSeedFetcher(client, HOSTS).fetch(plan(), single_file=False) is None
    assert set(requests) == {"archive.org"}  # the off-list host was never contacted


async def test_fetch_rejects_bytes_that_fail_the_hash() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(route(corrupt=True)))
    fetcher = WebSeedFetcher(client, HOSTS)
    assert await fetcher.fetch(plan(), single_file=False) is None
    assert fetcher.rejected == 1


async def test_fetch_skips_seeds_off_the_allow_list() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(route()))
    assert await WebSeedFetcher(client, HOSTS).fetch(plan("https://evil.example/d/"), False) is None


class Ranged(http.server.BaseHTTPRequestHandler):
    root: Path

    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:
        path = self.root / unquote(self.path.lstrip("/"))
        data = path.read_bytes()
        first, last = self.headers["Range"].removeprefix("bytes=").split("-")
        body = data[int(first) : int(last) + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def web_seeded(tmp_path: Path) -> Iterator[tuple[bytes, Path, int]]:
    pack = tmp_path / "seed" / "pack"
    pack.mkdir(parents=True)
    (pack / "a.mp4").write_bytes(bytes(range(256)) * 400)  # not piece-aligned
    (pack / "b.mp4").write_bytes(bytes(reversed(range(256))) * 300)
    Ranged.root = tmp_path / "seed"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ranged)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    creator = lt.create_torrent(lt.list_files(str(pack)), 16384, lt.create_torrent.v1_only)
    creator.add_url_seed(f"http://127.0.0.1:{server.server_address[1]}/")
    lt.set_piece_hashes(creator, str(tmp_path / "seed"))
    yield lt.bencode(creator.generate()), tmp_path, server.server_address[1]
    server.shutdown()


async def test_engine_fills_a_boundary_piece_through_the_fetcher(
    web_seeded: tuple[bytes, Path, int],
) -> None:
    torrent, root, _ = web_seeded
    options = EngineOptions("127.0.0.1", 0, 2, 1024 * 1024, 0, 0, False, False, False)
    async with httpx.AsyncClient() as client:
        engine = LibtorrentEngine(options, client)
        try:
            handle = await engine.add_torrent(
                TorrentInput("k", root / "cache", torrent_bytes=torrent,
                             web_seed_hosts=frozenset({"127.0.0.1"}))
            )  # fmt: skip
            files = lt.torrent_info(torrent).layout()
            first = min(range(files.num_files()), key=files.file_offset)
            expected = (root / "seed" / files.file_path(first)).read_bytes()
            await engine.select_files(handle, [first])
            reader = await engine.open_file_reader(handle, first)
            size = reader.size
            started = time.monotonic()
            # The first file's last bytes share a piece with the next file.
            assert (files.file_offset(first) + size) % 16384 != 0
            tail = await reader.read(size - 1000, 1000, timeout_seconds=15)
            assert tail == expected[-1000:]
            assert time.monotonic() - started < 10
            fetcher = engine.fetcher("k")
            assert fetcher is not None and fetcher.filled >= 1
            await reader.close()
        finally:
            await engine.close()


async def test_user_torrents_never_use_the_fetcher(web_seeded: tuple[bytes, Path, int]) -> None:
    torrent, root, _ = web_seeded
    options = EngineOptions("127.0.0.1", 0, 2, 1024 * 1024, 0, 0, False, False, False)
    async with httpx.AsyncClient() as client:
        engine = LibtorrentEngine(options, client)
        try:
            await engine.add_torrent(TorrentInput("k", root / "cache", torrent_bytes=torrent))
            assert engine.fetcher("k") is None
        finally:
            await engine.close()


def test_source_service_offers_hosts_only_for_enabled_catalogs() -> None:
    from app.core.config import Settings
    from app.providers.catalog.registry import build_catalog_registry

    client = httpx.AsyncClient()
    off = build_catalog_registry(Settings(_env_file=None), client)
    on = build_catalog_registry(
        Settings(_env_file=None, catalog_internet_archive_enabled=True),
        client,
    )
    assert off.get("internet_archive") is None
    provider = on.get("internet_archive")
    assert provider is not None and provider.web_seed_hosts == frozenset({"archive.org"})


_ = asyncio
