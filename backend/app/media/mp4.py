"""Finding an MP4's index (`moov`) from the start of the file. Pure functions.

A browser cannot start an MP4 without its `moov` box. Fast-start files put it before
the media data; others put it after, at the end of the file. The top-level box
headers in the first bytes say which, and exactly where the index begins.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

HEADER_PROBE_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class IndexLocation:
    at_start: bool
    start: int  # the index's first byte when it follows the media data
    end: int  # inclusive


def locate_index(head: bytes, size: int) -> IndexLocation | None:
    """Returns where the index is, or None when the head does not show it yet."""
    offset = 0
    while offset + 8 <= len(head):
        box_size, box_type = struct.unpack(">I4s", head[offset : offset + 8])
        if box_size == 1:
            if offset + 16 > len(head):
                return None
            box_size = struct.unpack(">Q", head[offset + 8 : offset + 16])[0]
        elif box_size == 0:
            box_size = size - offset  # the box runs to the end of the file
        if box_size < 8:
            return None  # malformed; let the browser decide
        if box_type == b"moov":
            return IndexLocation(True, 0, 0)
        if box_type == b"mdat":
            after = offset + box_size
            if after >= size:
                return None  # no index after the media: an unusual file
            return IndexLocation(False, after, size - 1)
        offset += box_size
    return None
