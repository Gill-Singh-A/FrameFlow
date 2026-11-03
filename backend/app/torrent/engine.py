"""The torrent engine contract, free of libtorrent types.

Phase 3 extends this with the reader and range-priority methods from CLAUDE.md §7.1.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


class TorrentEngineError(Exception):
    """An engine failure. The text is safe to show users."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MetadataTimeoutError(TorrentEngineError):
    def __init__(self) -> None:
        super().__init__("metadata_timeout", "No peer provided this torrent's metadata in time.")


@dataclass(frozen=True, slots=True)
class TorrentInput:
    key: str  # an opaque source ID, never a path
    save_path: Path
    magnet_uri: str | None = None
    torrent_bytes: bytes | None = None


@dataclass(frozen=True, slots=True)
class TorrentHandle:
    key: str


@dataclass(frozen=True, slots=True)
class TorrentInfo:
    torrent_bytes: bytes


@dataclass(frozen=True, slots=True)
class TorrentStatus:
    state: str
    has_metadata: bool
    progress: float
    total_done_bytes: int
    download_rate: int
    upload_rate: int
    peers: int
    seeds: int
    paused: bool
    error: str | None


@dataclass(frozen=True, slots=True)
class EngineDiagnostics:
    version: str
    running: bool
    listening: bool
    listen_port: int | None
    active_torrents: int


@runtime_checkable
class TorrentEngine(Protocol):
    async def add_torrent(self, source: TorrentInput) -> TorrentHandle: ...

    async def inspect_torrent(
        self, handle: TorrentHandle, timeout_seconds: float
    ) -> TorrentInfo: ...

    async def select_files(self, handle: TorrentHandle, file_indices: list[int]) -> None: ...

    async def get_status(self, handle: TorrentHandle) -> TorrentStatus: ...

    async def pause(self, handle: TorrentHandle) -> None: ...

    async def resume(self, handle: TorrentHandle) -> None: ...

    async def remove(self, handle: TorrentHandle, *, delete_data: bool = False) -> None: ...

    async def diagnostics(self) -> EngineDiagnostics: ...

    async def close(self) -> None: ...

    def is_active(self, key: str) -> bool: ...
