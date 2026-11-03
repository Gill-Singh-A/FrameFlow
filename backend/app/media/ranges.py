"""HTTP byte ranges (RFC 9110 §14). Pure functions, no I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


@dataclass(frozen=True, slots=True)
class ByteRange:
    start: int
    end: int  # inclusive

    @property
    def length(self) -> int:
        return self.end - self.start + 1


class UnsatisfiableRange(Exception):
    pass


def parse_range(header: str | None, size: int) -> ByteRange | None:
    """Returns the requested range, or None to serve the whole representation.

    Syntactically invalid headers are ignored, as the RFC requires. Several ranges
    in one request are also answered with the whole file rather than multipart.
    """
    if not header:
        return None
    match = _RANGE.match(header.strip().replace(" ", ""))
    if match is None:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:  # suffix: the final N bytes
        suffix = int(last)
        if suffix == 0 or size == 0:
            raise UnsatisfiableRange
        return ByteRange(max(size - suffix, 0), size - 1)
    start = int(first)
    if start >= size:
        raise UnsatisfiableRange
    end = int(last) if last else size - 1
    if end < start:
        return None
    return ByteRange(start, min(end, size - 1))


def clamp(byte_range: ByteRange, max_bytes: int) -> ByteRange:
    """Shortens a range. A 206 may carry less than asked; Content-Range says what."""
    return ByteRange(byte_range.start, min(byte_range.end, byte_range.start + max_bytes - 1))
