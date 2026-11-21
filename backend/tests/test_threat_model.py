"""Threat-model checks not covered by a feature's own tests. See docs/threat-model.md."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import pytest

from app.media import probe
from app.media.gateway import GatewayTarget, MediaGateway
from tests.conftest import Harness

REPO = Path(__file__).resolve().parents[2]


async def test_probe_cannot_be_fed_options_through_a_file_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[Any, ...]] = []

    async def capture(*arguments: Any, **_: Any) -> Any:
        seen.append(arguments)
        raise OSError("stop here")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    with pytest.raises(probe.ProbeError):
        await probe.probe_file("ffprobe", "-f lavfi -i http://169.254.169.254/x")
    arguments = seen[0]
    # The path is one argument, behind the file: protocol, after a file-only whitelist.
    assert arguments[-1] == "file:-f lavfi -i http://169.254.169.254/x"
    assert arguments[arguments.index("-protocol_whitelist") + 1] == "file"


async def test_gateway_listens_on_loopback_and_resists_abuse() -> None:
    async def read(offset: int, length: int, _timeout: float) -> bytes:
        return b"x" * length

    async def on_read(_: int) -> None:
        return None

    gateway = MediaGateway()
    await gateway.start()
    try:
        key, url = gateway.register(GatewayTarget(1024, "video/mp4", read, on_read, lambda: True))
        assert url.startswith("http://127.0.0.1:")
        port = int(url.rsplit(":", 1)[1].split("/")[0])

        async def send(raw: bytes) -> bytes:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(raw)
            await writer.drain()
            data = await asyncio.wait_for(reader.read(), 5)
            writer.close()
            return data

        huge = f"GET /{key} HTTP/1.1\r\nX: {'a' * 70_000}\r\n\r\n".encode()
        assert (await send(huge)).startswith(b"HTTP/1.1 431")
        assert (await send(b"garbage\r\n\r\n")).startswith(b"HTTP/1.1 400")
        assert (await send(f"GET /{key}/../x HTTP/1.1\r\n\r\n".encode())).startswith(
            b"HTTP/1.1 404"
        )
    finally:
        await gateway.stop()


UNLICENSED_INDEXES = re.compile(
    r"piratebay|thepiratebay|1337x|rarbg|torrentgalaxy|kickass|limetorrents|eztv|yts\.mx|"
    r"torrentz2|zooqle|magnetdl|torlock|nyaa",
    re.I,
)


_TORRENT_SEARCH_PATHS = {
    "backend/app/providers/torrent_search",
    "backend/app/services/torrent_search.py",
    "backend/app/api/v1/torrent_search.py",
    "backend/app/schemas/torrent_search.py",
    "backend/app/core/config.py",
    "frontend/src/features/sources/TorrentSearchDialog.tsx",
    "frontend/src/api/hooks.ts",
    "frontend/src/api/types.ts",
}


def _in_torrent_search(path: Path) -> bool:
    rel = str(path.relative_to(REPO))
    return any(rel == allowed or rel.startswith(allowed + "/") for allowed in _TORRENT_SEARCH_PATHS)


def test_no_unlicensed_index_appears_in_the_code() -> None:
    """No unlicensed index is integrated outside the torrent-search feature."""
    offenders = []
    for root in (REPO / "backend" / "app", REPO / "frontend" / "src", REPO / "frontend" / "e2e"):
        for path in root.rglob("*"):
            code = path.suffix in {".py", ".ts", ".tsx", ".mjs", ".js"} and path.is_file()
            if (
                code
                and not _in_torrent_search(path)
                and UNLICENSED_INDEXES.search(path.read_text(errors="ignore"))
            ):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


async def test_restart_discards_conversion_leftovers_and_keeps_downloads(
    harness: Harness,
) -> None:
    async with harness() as app:
        settings = app.container.settings
    leftover = settings.hls_dir / "0b9cbd0a-3c2a-4c9a-9a51-0a8d5f8b2c11"
    leftover.mkdir(parents=True)
    (leftover / "g1-00000.ts").write_bytes(b"x")
    (leftover / "g1-00001.ts.tmp").write_bytes(b"x")
    download = settings.media_cache_dir / "5fb0f3b4-8a8e-4d3c-9d1e-8f1b5f6f2a10"
    download.mkdir(parents=True)
    (download / "film.mkv").write_bytes(b"x" * 4096)
    async with harness():
        assert not leftover.exists(), "segments from before a restart belong to no session"
        assert (download / "film.mkv").exists(), "downloaded media survives a restart"
