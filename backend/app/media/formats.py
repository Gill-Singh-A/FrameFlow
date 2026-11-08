"""Direct-play hints by container. The exact decision uses probed codecs; see
`capabilities.py`."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath


class Playability(StrEnum):
    DIRECT = "direct"  # every mainstream browser plays the container
    BROWSER_DEPENDENT = "browser_dependent"  # some browsers do; the player checks
    NEEDS_TRANSCODE = "needs_transcode"


@dataclass(frozen=True, slots=True)
class Format:
    content_type: str
    playability: Playability
    extension: str


_FORMATS = {
    ".mp4": ("video/mp4", Playability.DIRECT),
    ".m4v": ("video/mp4", Playability.DIRECT),
    ".webm": ("video/webm", Playability.DIRECT),
    ".mkv": ("video/x-matroska", Playability.BROWSER_DEPENDENT),
    ".mov": ("video/quicktime", Playability.BROWSER_DEPENDENT),
    ".ogv": ("video/ogg", Playability.BROWSER_DEPENDENT),
}


def format_for(path: str) -> Format:
    extension = PurePosixPath(path).suffix.casefold()
    content_type, playability = _FORMATS.get(
        extension, ("application/octet-stream", Playability.NEEDS_TRANSCODE)
    )
    return Format(content_type, playability, extension.lstrip(".") or "bin")
