from __future__ import annotations

import pytest

from app.media.formats import Playability, format_for
from app.media.ranges import ByteRange, UnsatisfiableRange, clamp, parse_range
from app.services.progress import reached_watched
from app.torrent.pieces import (
    FileGeometry,
    contiguous_bytes,
    downloaded_spans,
    playback_window,
)

SIZE = 1000


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("", None),
        ("bytes=0-99", ByteRange(0, 99)),
        ("bytes=100-", ByteRange(100, 999)),
        ("bytes=-100", ByteRange(900, 999)),
        ("bytes=-5000", ByteRange(0, 999)),
        ("bytes=900-5000", ByteRange(900, 999)),
        ("bytes=999-999", ByteRange(999, 999)),
        ("bytes = 5 - 9", ByteRange(5, 9)),
        ("bytes=9-5", None),  # invalid, so ignored
        ("bytes=0-1,5-9", None),  # several ranges answered with the whole file
        ("items=0-9", None),
        ("bytes=abc", None),
        ("bytes=-", None),
    ],
)
def test_parse_range(header: str | None, expected: ByteRange | None) -> None:
    assert parse_range(header, SIZE) == expected


@pytest.mark.parametrize("header", ["bytes=1000-", "bytes=5000-6000", "bytes=-0"])
def test_unsatisfiable_ranges(header: str) -> None:
    with pytest.raises(UnsatisfiableRange):
        parse_range(header, SIZE)


def test_empty_file_suffix_is_unsatisfiable() -> None:
    with pytest.raises(UnsatisfiableRange):
        parse_range("bytes=-1", 0)


def test_clamp_bounds_response_size() -> None:
    assert clamp(ByteRange(10, 999), 100) == ByteRange(10, 109)
    assert clamp(ByteRange(10, 20), 100) == ByteRange(10, 20)


@pytest.mark.parametrize(
    ("path", "content_type", "playability"),
    [
        ("a/b.MP4", "video/mp4", Playability.DIRECT),
        ("b.webm", "video/webm", Playability.DIRECT),
        ("b.mkv", "video/x-matroska", Playability.BROWSER_DEPENDENT),
        ("b.avi", "application/octet-stream", Playability.NEEDS_TRANSCODE),
        ("b.ts", "application/octet-stream", Playability.NEEDS_TRANSCODE),
    ],
)
def test_formats(path: str, content_type: str, playability: Playability) -> None:
    result = format_for(path)
    assert (result.content_type, result.playability) == (content_type, playability)


# A 100-byte file that starts 30 bytes into a torrent of 16-byte pieces.
GEOMETRY = FileGeometry(file_index=1, offset=30, size=100, piece_length=16, num_pieces=9)


def test_piece_mapping_accounts_for_file_offset() -> None:
    assert GEOMETRY.first_piece == 1  # byte 30 is in piece 1
    assert GEOMETRY.last_piece == 8  # byte 129 is in piece 8
    assert list(GEOMETRY.pieces_for(0, 1)) == [1]
    assert list(GEOMETRY.pieces_for(2, 17)) == [2]
    assert GEOMETRY.piece_file_span(1) == (0, 2)
    assert GEOMETRY.piece_file_span(8) == (98, 100)


def test_piece_at_clamps_out_of_range_bytes() -> None:
    assert GEOMETRY.piece_at(-50) == 1
    assert GEOMETRY.piece_at(10_000) == 8


def test_window_moves_with_the_playhead() -> None:
    before = playback_window(GEOMETRY, playhead=0, forward_bytes=32, backward_bytes=8)
    after = playback_window(GEOMETRY, playhead=80, forward_bytes=32, backward_bytes=8)
    assert (before.first, before.last) == (1, 3)  # byte 32 is torrent byte 62
    assert (after.first, after.last) == (6, 8)


def test_contiguous_bytes_stops_at_first_gap() -> None:
    # Pieces 2, 3, 4 from byte 5: present, present, missing.
    # Byte 5 sits in piece 2, which with piece 3 ends at file byte 34.
    assert contiguous_bytes(GEOMETRY, 5, [True, True, False, True], limit=1000) == 29
    assert contiguous_bytes(GEOMETRY, 5, [False], limit=1000) == 0
    assert contiguous_bytes(GEOMETRY, 5, [True, True], limit=20) == 20
    assert contiguous_bytes(GEOMETRY, 100, [True], limit=20) == 0


def test_downloaded_spans_report_every_run_not_just_the_first() -> None:
    """A file arrives in priority tiers, so what is on disk is several runs."""
    # Pieces 1..8 cover the file. The start, a gap, a middle run, a gap, the tail.
    have = [True, True, False, False, True, True, False, True]
    assert downloaded_spans(GEOMETRY, have, 64) == ((0, 18), (50, 82), (98, 100))
    assert downloaded_spans(GEOMETRY, [False] * 8, 64) == ()
    assert downloaded_spans(GEOMETRY, [True] * 8, 64) == ((0, 100),)


def test_downloaded_spans_merge_across_their_smallest_gaps_when_capped() -> None:
    """Small pieces could otherwise make the status response large."""
    # Three runs: 0-18, 50-82, 98-100. The 98-100 tail is nearest to 50-82.
    have = [True, True, False, False, True, True, False, True]
    capped = downloaded_spans(GEOMETRY, have, 2)
    assert capped == ((0, 18), (50, 100))
    assert downloaded_spans(GEOMETRY, have, 1) == ((0, 100),)
    # Merging only ever claims a gap is filled; no run is ever dropped.
    assert capped[0][0] == 0
    assert capped[-1][1] == 100


@pytest.mark.parametrize(
    ("position", "duration", "watched"),
    [(89, 100, False), (90, 100, True), (50, None, False), (10, 0, False)],
)
def test_watched_threshold(position: float, duration: float | None, watched: bool) -> None:
    assert reached_watched(position, duration, 0.9) is watched


def test_implausible_metadata_runtime_falls_back_to_default(tmp_path: object) -> None:
    from app.core.config import Settings
    from app.services.playback import PlaybackManager

    manager = PlaybackManager(Settings(_env_file=None), None, None, None)  # type: ignore[arg-type]
    default = 6000 * 1000 / 8
    assert manager.initial_byte_rate(15_000_000, None) == default
    assert manager.initial_byte_rate(15_000_000, 8160) == default  # 15 MB over 136 minutes
    assert manager.initial_byte_rate(1_500_000_000, 6000) == 250_000  # 2 Mbit/s: plausible


def _box(kind: bytes, size: int, body: bytes = b"") -> bytes:
    import struct

    return struct.pack(">I4s", size, kind) + body


def test_fast_start_mp4_has_its_index_first() -> None:
    from app.media.mp4 import locate_index

    head = _box(b"ftyp", 24, b"\0" * 16) + _box(b"moov", 1000)
    location = locate_index(head, 10_000)
    assert location is not None and location.at_start


def test_index_after_media_is_located_exactly() -> None:
    from app.media.mp4 import locate_index

    # The layout of the Internet Archive file that exposed this: ftyp, uuid, mdat, moov.
    head = _box(b"ftyp", 24, b"\0" * 16) + _box(b"uuid", 68, b"\0" * 60) + _box(b"mdat", 9_000)
    location = locate_index(head, 10_000)
    assert location is not None
    assert (location.at_start, location.start, location.end) == (False, 9_092, 9_999)


def test_large_mdat_size_is_read() -> None:
    import struct

    from app.media.mp4 import locate_index

    big = 5 * 1024**3
    head = _box(b"ftyp", 16, b"\0" * 8) + struct.pack(">I4sQ", 1, b"mdat", big)
    location = locate_index(head, big + 1000)
    assert location is not None and location.start == 16 + big


@pytest.mark.parametrize(
    "head",
    [b"", b"\0\0\0\x18ftyp", _box(b"ftyp", 3), _box(b"ftyp", 24, b"\0" * 16)],
)
def test_unknown_layouts_return_none(head: bytes) -> None:
    from app.media.mp4 import locate_index

    assert locate_index(head, 10_000) is None
