"""Byte and piece arithmetic for one file inside a torrent. Pure functions."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FileGeometry:
    file_index: int
    offset: int  # the file's first byte within the torrent
    size: int
    piece_length: int
    num_pieces: int  # in the whole torrent

    def piece_at(self, file_byte: int) -> int:
        clamped = min(max(file_byte, 0), max(self.size - 1, 0))
        return (self.offset + clamped) // self.piece_length

    @property
    def first_piece(self) -> int:
        return self.piece_at(0)

    @property
    def last_piece(self) -> int:
        return self.piece_at(self.size - 1)

    def pieces_for(self, start: int, end: int) -> range:
        """Pieces covering file bytes [start, end], inclusive."""
        return range(self.piece_at(start), self.piece_at(end) + 1)

    def piece_file_span(self, piece: int) -> tuple[int, int]:
        """The file bytes a piece covers, as [start, end)."""
        start = piece * self.piece_length - self.offset
        return max(start, 0), min(start + self.piece_length, self.size)


@dataclass(frozen=True, slots=True)
class Window:
    """The pieces kept urgent around the playhead."""

    first: int
    last: int


def playback_window(
    geometry: FileGeometry, playhead: int, forward_bytes: int, backward_bytes: int
) -> Window:
    first = geometry.piece_at(playhead - backward_bytes)
    last = geometry.piece_at(playhead + forward_bytes)
    return Window(first, last)


def downloaded_spans(
    geometry: FileGeometry, have: list[bool], max_spans: int
) -> tuple[tuple[int, int], ...]:
    """The file's byte ranges that are on disk, as `[start, end)`, in order.

    `have[i]` describes piece `geometry.first_piece + i`. Playback fills a file in
    priority tiers rather than in order, so what is downloaded is usually several
    runs: the startup span, the window around the playhead, and a container index at
    the end. Reporting them as runs is the only honest shape; a single number from
    the start would claim bytes that are not there.

    Runs are merged across their smallest gaps until at most `max_spans` remain, so
    the payload stays bounded on a torrent with small pieces while the picture keeps
    its shape. Merging only ever overstates a gap as filled, never a run as missing.
    """
    runs: list[list[int]] = []
    first = geometry.first_piece
    for offset, present in enumerate(have):
        if not present:
            continue
        start, end = geometry.piece_file_span(first + offset)
        if runs and runs[-1][1] >= start:
            runs[-1][1] = end
        else:
            runs.append([start, end])
    if max_spans >= 1 and len(runs) > max_spans:
        gaps = sorted(runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1))
        widest_merged = gaps[len(runs) - max_spans - 1]
        merged = [runs[0]]
        for run in runs[1:]:
            if run[0] - merged[-1][1] <= widest_merged:
                merged[-1][1] = run[1]
            else:
                merged.append(run)
        runs = merged
    return tuple((start, end) for start, end in runs)


def contiguous_bytes(geometry: FileGeometry, start: int, have: list[bool], limit: int) -> int:
    """Bytes available from `start` before the first missing piece, up to `limit`.

    `have[i]` describes piece `geometry.piece_at(start) + i`.
    """
    if start >= geometry.size:
        return 0
    available = 0
    first = geometry.piece_at(start)
    for offset, present in enumerate(have):
        if not present:
            break
        _, span_end = geometry.piece_file_span(first + offset)
        available = span_end - start
        if available >= limit:
            return limit
    return max(min(available, limit), 0)
