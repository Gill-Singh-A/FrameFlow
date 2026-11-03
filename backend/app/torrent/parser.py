"""Safe parsing of `.torrent` metadata.

libtorrent quietly rewrites hostile paths (`../../x` becomes `name/_/_/x`), which would
hide an attack. The raw bencoded structure is therefore checked first, and a bad
path rejects the whole torrent. Nothing here touches the network.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import libtorrent as lt

from app.torrent.validation import (
    TorrentLimits,
    TorrentValidationError,
    media_kind,
    safe_relative_path,
)

MAX_TREE_DEPTH = 32


@dataclass(frozen=True, slots=True)
class ManifestFile:
    index: int
    path: str
    size_bytes: int
    media_kind: str


@dataclass(frozen=True, slots=True)
class ParsedTorrent:
    info_hash: str
    is_v2_only: bool
    name: str
    piece_length: int
    total_size_bytes: int
    file_count: int
    files: tuple[ManifestFile, ...]  # playable and subtitle files only
    hidden_file_count: int


def _invalid(message: str = "This is not a valid torrent file.") -> TorrentValidationError:
    return TorrentValidationError("invalid_torrent", message)


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, str):
        return value
    raise _invalid()


def _v1_paths(info: dict[bytes, Any]) -> Iterator[list[str]]:
    for entry in info[b"files"]:
        if not isinstance(entry, dict):
            raise _invalid()
        if b"p" in entry.get(b"attr", b""):
            continue  # BEP 47 padding files have reserved names
        path = entry.get(b"path.utf-8") or entry.get(b"path")
        if not isinstance(path, list):
            raise _invalid()
        yield [_text(part) for part in path]


def _v2_paths(tree: Any, prefix: list[str], depth: int = 0) -> Iterator[list[str]]:
    if depth > MAX_TREE_DEPTH or not isinstance(tree, dict):
        raise _invalid()
    for key, value in tree.items():
        if key == b"":  # a leaf: the parent key was the file name
            yield prefix
        else:
            yield from _v2_paths(value, [*prefix, _text(key)], depth + 1)


def _raw_paths(info: dict[bytes, Any]) -> Iterator[list[str]]:
    name = _text(info.get(b"name.utf-8") or info.get(b"name") or b"")
    if not name:
        raise _invalid()
    if b"file tree" in info:
        yield from ([name, *path] for path in _v2_paths(info[b"file tree"], []))
    elif b"files" in info:
        if not isinstance(info[b"files"], list):
            raise _invalid()
        yield from ([name, *path] for path in _v1_paths(info))
    else:
        yield [name]


def parse_torrent(data: bytes, limits: TorrentLimits) -> ParsedTorrent:
    if len(data) > limits.max_metadata_bytes:
        raise TorrentValidationError("torrent_too_large", "This torrent file is too large.")
    try:
        decoded: Any = lt.bdecode(data)
    except (RuntimeError, ValueError) as exc:
        raise _invalid() from exc
    info = decoded.get(b"info") if isinstance(decoded, dict) else None
    if not isinstance(info, dict):
        raise _invalid()

    for count, components in enumerate(_raw_paths(info), start=1):
        if count > limits.max_files:
            raise TorrentValidationError(
                "torrent_too_many_files", "This torrent has too many files."
            )
        safe_relative_path(components, max_length=limits.max_path_length)

    try:
        torrent = lt.torrent_info(data)
    except (RuntimeError, ValueError) as exc:
        raise _invalid() from exc

    layout = torrent.layout()
    files: list[ManifestFile] = []
    file_count = 0
    for index in range(layout.num_files()):
        flags = layout.file_flags(index)
        if flags & layout.flag_symlink:
            raise TorrentValidationError(
                "unsafe_torrent_path", "This torrent contains a symbolic link."
            )
        if flags & layout.flag_pad_file:
            continue
        file_count += 1
        path = safe_relative_path(
            layout.file_path(index).split("/"), max_length=limits.max_path_length
        )
        kind = media_kind(path)
        if kind != "other":
            files.append(ManifestFile(index, path, layout.file_size(index), kind))

    if file_count == 0:
        raise _invalid("This torrent lists no files.")
    if torrent.total_size() > limits.max_total_bytes:
        raise TorrentValidationError("torrent_too_big", "This torrent exceeds the size limit.")

    hashes = torrent.info_hashes()
    v2_only = not hashes.has_v1()
    return ParsedTorrent(
        info_hash=str(hashes.v2 if v2_only else hashes.v1),
        is_v2_only=v2_only,
        name=_text(torrent.name())[:200],
        piece_length=torrent.piece_length(),
        total_size_bytes=torrent.total_size(),
        file_count=file_count,
        files=tuple(files),
        hidden_file_count=file_count - len(files),
    )


def metadata_to_torrent_bytes(info_section: bytes) -> bytes:
    """Wraps a swarm-provided info dictionary so that it takes the same parser path."""
    return b"d4:info" + info_section + b"e"
