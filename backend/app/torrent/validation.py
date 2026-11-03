"""Validation for untrusted torrent input. Pure Python, with no engine dependency."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, urlsplit

MAX_MAGNET_LENGTH = 8192
MAX_TRACKERS = 50
MAX_COMPONENT_BYTES = 255

VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".ts", ".m2ts", ".mpg", ".mpeg", ".ogv"}
)
SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".ssa", ".vtt"})

_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_BTIH_HEX = re.compile(r"^[0-9a-fA-F]{40}$")
_BTIH_BASE32 = re.compile(r"^[A-Za-z2-7]{32}$")
_BTMH = re.compile(r"^1220([0-9a-fA-F]{64})$")
_TRACKER_SCHEMES = frozenset({"http", "https", "udp", "wss"})


class TorrentValidationError(Exception):
    """Rejected input. `message` is safe to show, and never echoes the input."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class TorrentLimits:
    max_metadata_bytes: int
    max_files: int
    max_total_bytes: int
    max_path_length: int


def _invalid_path() -> TorrentValidationError:
    return TorrentValidationError("unsafe_torrent_path", "This torrent contains an unsafe path.")


def normalize_component(component: str) -> str:
    text = unicodedata.normalize("NFC", component)
    if text in {"", ".", ".."}:
        raise _invalid_path()
    if "/" in text or "\\" in text or any(unicodedata.category(c) in {"Cc", "Cf"} for c in text):
        raise _invalid_path()
    if ":" in text or text[-1] in {" ", "."}:  # drive letters, NTFS streams, Windows trimming
        raise _invalid_path()
    if text.split(".", 1)[0].casefold() in _DEVICE_NAMES:
        raise _invalid_path()
    if len(text.encode("utf-8", "surrogatepass")) > MAX_COMPONENT_BYTES:
        raise _invalid_path()
    return text


def safe_relative_path(components: Sequence[str], *, max_length: int) -> str:
    """Joins path components, or refuses. Never repairs a hostile path."""
    if not components:
        raise _invalid_path()
    path = "/".join(normalize_component(c) for c in components)
    if len(path.encode("utf-8", "surrogatepass")) > max_length:
        raise _invalid_path()
    return path


def media_kind(path: str) -> str:
    suffix = PurePosixPath(path).suffix.casefold()
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in SUBTITLE_EXTENSIONS:
        return "subtitle"
    return "other"


@dataclass(frozen=True, slots=True)
class ParsedMagnet:
    info_hash: str
    is_v2: bool
    display_name: str | None
    trackers: tuple[str, ...]

    def canonical_uri(self) -> str:
        """A URI rebuilt from validated parts. The input is never stored or logged."""
        topic = f"urn:btmh:1220{self.info_hash}" if self.is_v2 else f"urn:btih:{self.info_hash}"
        parts = [f"xt={topic}"]
        if self.display_name:
            parts.append(f"dn={quote(self.display_name, safe='')}")
        parts.extend(f"tr={quote(tracker, safe='')}" for tracker in self.trackers)
        return "magnet:?" + "&".join(parts)


def _invalid_magnet() -> TorrentValidationError:
    return TorrentValidationError("invalid_magnet", "This is not a valid BitTorrent magnet link.")


def _parse_topic(topic: str) -> tuple[str, bool] | None:
    lowered = topic.lower()
    if lowered.startswith("urn:btih:"):
        value = topic[len("urn:btih:") :]
        if _BTIH_HEX.match(value):
            return value.lower(), False
        if _BTIH_BASE32.match(value):
            try:
                return base64.b32decode(value.upper()).hex(), False
            except binascii.Error:
                return None
    if lowered.startswith("urn:btmh:") and (match := _BTMH.match(topic[len("urn:btmh:") :])):
        return match.group(1).lower(), True
    return None


def _usable_tracker(url: str) -> bool:
    """Trackers are fetched by the server, so internal addresses are dropped."""
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.scheme not in _TRACKER_SCHEMES or not host or len(url) > 512:
        return False
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True


def parse_magnet(uri: str) -> ParsedMagnet:
    if len(uri) > MAX_MAGNET_LENGTH or not uri.lower().startswith("magnet:?"):
        raise _invalid_magnet()
    try:
        pairs = parse_qsl(uri[len("magnet:?") :], strict_parsing=True, max_num_fields=200)
    except ValueError as exc:
        raise _invalid_magnet() from exc

    topics = [parsed for key, value in pairs if key == "xt" and (parsed := _parse_topic(value))]
    if not topics:
        raise _invalid_magnet()
    info_hash, is_v2 = sorted(topics, key=lambda topic: topic[1])[0]  # prefer v1 for hybrids

    names = [value for key, value in pairs if key == "dn"]
    name = "".join(c for c in names[0] if unicodedata.category(c) != "Cc")[:200] if names else None
    trackers = dict.fromkeys(
        value for key, value in pairs if key == "tr" and _usable_tracker(value)
    )
    return ParsedMagnet(info_hash, is_v2, name or None, tuple(list(trackers)[:MAX_TRACKERS]))
