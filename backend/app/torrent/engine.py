"""The torrent engine contract, free of libtorrent types."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.torrent.pieces import FileGeometry


class TorrentEngineError(Exception):
    """An engine failure. The text is safe to show users."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ReadTimeoutError(TorrentEngineError):
    def __init__(self) -> None:
        super().__init__("read_timeout", "The requested part of the file did not arrive in time.")


class MetadataTimeoutError(TorrentEngineError):
    def __init__(self) -> None:
        super().__init__("metadata_timeout", "No peer provided this torrent's metadata in time.")


@dataclass(frozen=True, slots=True)
class TorrentInput:
    key: str  # an opaque source ID, never a path
    save_path: Path
    magnet_uri: str | None = None
    torrent_bytes: bytes | None = None
    resume_data: bytes | None = None
    # Hosts that may serve this torrent's pieces over HTTP. Only an allow-listed catalog
    # sets these; a user-supplied torrent's web seeds are never fetched directly.
    web_seed_hosts: frozenset[str] = frozenset()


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


class SeekableTorrentReader(Protocol):
    """Random-access reads of one file. It exposes no filesystem path."""

    @property
    def size(self) -> int: ...

    @property
    def waiting(self) -> bool:
        """True while a read is blocked on pieces that have not arrived."""
        ...

    async def read(self, offset: int, length: int, timeout_seconds: float) -> bytes: ...

    async def close(self) -> None: ...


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

    async def remove(self, handle: TorrentHandle, *, delete_data: bool = False) -> bytes | None:
        """Removes a torrent, returning resume data unless its data was deleted."""
        ...

    async def file_geometry(self, handle: TorrentHandle, file_index: int) -> FileGeometry: ...

    async def open_file_reader(
        self, handle: TorrentHandle, file_index: int
    ) -> SeekableTorrentReader: ...

    async def prioritize_range(
        self,
        handle: TorrentHandle,
        file_index: int,
        start_byte: int,
        end_byte: int,
        deadline_ms: int,
    ) -> None: ...

    async def set_sequential_window(
        self,
        handle: TorrentHandle,
        file_index: int,
        start_byte: int,
        window_bytes: int,
        *,
        backward_bytes: int = 0,
        near_bytes: int = 0,
        pinned: tuple[tuple[int, int], ...] = (),
    ) -> None: ...

    async def clear_deadlines(self, handle: TorrentHandle) -> None: ...

    async def local_path(self, handle: TorrentHandle, file_index: int) -> Path:
        """The verified cache path of a file, for trusted local tools such as ffprobe.

        It is never returned to an API client.
        """
        ...

    async def available_bytes(
        self, handle: TorrentHandle, file_index: int, offset: int, limit: int
    ) -> int: ...

    async def have_pieces(self, handle: TorrentHandle, first: int, last: int) -> list[bool]:
        """Which pieces in `[first, last]` are verified on disk, in that order."""
        ...

    async def diagnostics(self) -> EngineDiagnostics: ...

    async def close(self) -> None: ...

    def is_active(self, key: str) -> bool: ...
