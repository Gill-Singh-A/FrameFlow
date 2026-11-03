"""A deterministic local swarm: synthetic bytes, real libtorrent sessions, no public network."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import libtorrent as lt

PIECE_SIZE = 16 * 1024
VIDEO_SIZE = 4 * 1024 * 1024


def _bytes(seed: int, size: int) -> bytes:
    return random.Random(seed).randbytes(size)  # noqa: S311  (fixture data, not cryptography)


@dataclass(frozen=True, slots=True)
class Fixture:
    root: Path
    torrent: bytes
    info_hash: str

    @property
    def magnet(self) -> str:
        return f"magnet:?xt=urn:btih:{self.info_hash}&dn=Test+Pack"


def build_fixture(root: Path, name: str = "Test.Pack.2019.1080p") -> Fixture:
    pack = root / name
    pack.mkdir(parents=True)
    (pack / "Test.Pack.2019.1080p.mkv").write_bytes(_bytes(1, VIDEO_SIZE))
    (pack / "bonus.mp4").write_bytes(_bytes(2, VIDEO_SIZE))
    (pack / "subs.srt").write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    (pack / "readme.txt").write_bytes(b"not media")
    (pack / "setup.exe").write_bytes(b"MZ not media")
    creator = lt.create_torrent(lt.list_files(str(pack)), PIECE_SIZE, lt.create_torrent.v1_only)
    lt.set_piece_hashes(creator, str(root))
    torrent = lt.bencode(creator.generate())
    info = lt.torrent_info(torrent)
    return Fixture(root, torrent, str(info.info_hashes().v1))


def local_session() -> Any:
    return lt.session(
        {
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "allow_multiple_connections_per_ip": True,
        }
    )


class LocalSeeder:
    def __init__(self, fixture: Fixture, upload_kib: int = 0) -> None:
        self.session = local_session()
        self.limit(upload_kib)
        params = lt.load_torrent_buffer(fixture.torrent)
        params.save_path = str(fixture.root)
        self.handle = self.session.add_torrent(params)
        deadline = time.monotonic() + 30
        while not self.handle.status().is_seeding:
            if time.monotonic() > deadline:
                raise TimeoutError("the fixture seeder never finished checking")
            time.sleep(0.02)

    def limit(self, upload_kib: int) -> None:
        """Caps upload speed, to model a slow swarm. Zero means unlimited.

        libtorrent exempts loopback peers from global limits, so the local peer class
        carries the limit.
        """
        local = lt.session.local_peer_class_id
        peer_class = dict(self.session.get_peer_class(local))
        peer_class.update(upload_limit=upload_kib * 1024, upload_priority=1, download_priority=1)
        self.session.set_peer_class(local, peer_class)

    @property
    def port(self) -> int:
        return int(self.session.listen_port())

    @property
    def uploaded(self) -> int:
        return int(self.handle.status().total_payload_upload)

    def close(self) -> None:
        self.session.remove_torrent(self.handle)
        self.session = None


def craft_torrent(info: Any) -> bytes:
    """Bencodes an info dictionary, including deliberately hostile ones."""
    entry: Any = {b"info": info}
    return lt.bencode(entry)


def multi_file_info(paths: list[list[bytes]]) -> dict[bytes, Any]:
    return {
        b"name": b"pack",
        b"piece length": PIECE_SIZE,
        b"pieces": b"a" * 20,
        b"files": [{b"length": 10, b"path": path} for path in paths],
    }


def build_single_file(directory: Path, file: Path, piece_size: int = PIECE_SIZE) -> Fixture:
    """A torrent of one existing file, seeded from `directory`."""
    creator = lt.create_torrent(lt.list_files(str(file)), piece_size, lt.create_torrent.v1_only)
    lt.set_piece_hashes(creator, str(directory))
    torrent = lt.bencode(creator.generate())
    return Fixture(directory, torrent, str(lt.torrent_info(torrent).info_hashes().v1))


def build_pack(root: Path, files: dict[str, bytes], piece_size: int = PIECE_SIZE) -> Fixture:
    """A multi-file torrent of the given relative paths under `root`."""
    name = next(iter(files)).split("/", 1)[0]
    for relative, data in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    creator = lt.create_torrent(
        lt.list_files(str(root / name)), piece_size, lt.create_torrent.v1_only
    )
    lt.set_piece_hashes(creator, str(root))
    torrent = lt.bencode(creator.generate())
    return Fixture(root, torrent, str(lt.torrent_info(torrent).info_hashes().v1))
