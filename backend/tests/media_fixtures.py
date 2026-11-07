"""Synthetic test videos, generated with FFmpeg. No copyrighted media is involved."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


def require_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if binary is None:
        pytest.skip("FFmpeg is required for playback fixtures")
    return binary


def make_clip(path: Path, *, seconds: int = 60, faststart: bool = True) -> Path:
    """A test-pattern H.264/AAC MP4 at a few megabits, so it spans many pieces."""
    ffmpeg = require_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    arguments = [
        ffmpeg, "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds),
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2M", "-pix_fmt", "yuv420p",
        "-g", "48", "-c:a", "aac", "-b:a", "96k", "-threads", "1",
        "-fflags", "+bitexact", "-map_metadata", "-1",
        *(["-movflags", "+faststart"] if faststart else []),
        str(path),
    ]  # fmt: skip
    subprocess.run(arguments, check=True, timeout=180)  # noqa: S603  (fixed argument list)
    return path


SRT = (
    "1\r\n00:00:01,000 --> 00:00:03,500\r\n<i>First line</i> <script>alert(1)</script>\r\n\r\n"
    "2\r\n00:00:04,000 --> 00:00:06,000\r\nSecond line\r\n"
)
ASS = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:02.00,0:00:04.00,Default,,0,0,0,,Bonjour {\\i1}le monde{\\i0}
"""  # noqa: E501


def make_tracks_clip(path: Path, seconds: int = 20) -> Path:
    """An MKV with two audio languages and an embedded text subtitle."""
    ffmpeg = require_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    srt = path.with_suffix(".embedded.srt")
    srt.write_text(SRT)
    arguments = [
        ffmpeg, "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
        "-i", str(srt), "-t", str(seconds),
        "-map", "0", "-map", "1", "-map", "2", "-map", "3",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fra",
        "-metadata:s:a:1", "title=Commentary", "-metadata:s:s:0", "language=eng",
        str(path),
    ]  # fmt: skip
    subprocess.run(arguments, check=True, timeout=120)  # noqa: S603  (fixed argument list)
    srt.unlink()
    return path


LONG_SRT = (
    "1\r\n00:00:01,000 --> 00:00:03,000\r\nOpening line\r\n\r\n"
    "2\r\n00:00:20,000 --> 00:00:22,000\r\nMiddle line\r\n\r\n"
    "3\r\n00:00:33,000 --> 00:00:35,000\r\nClosing line\r\n"
)


def make_legacy_clip(path: Path, seconds: int = 40) -> Path:
    """An MKV no browser plays: MPEG-4 Part 2 video, two MP3 tracks, a text subtitle."""
    ffmpeg = require_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    srt = path.with_suffix(".embedded.srt")
    srt.write_text(LONG_SRT)
    arguments = [
        ffmpeg, "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
        "-i", str(srt), "-t", str(seconds),
        "-map", "0", "-map", "1", "-map", "2", "-map", "3",
        "-c:v", "mpeg4", "-q:v", "5", "-g", "48", "-c:a", "libmp3lame", "-b:a", "96k",
        "-c:s", "srt",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fra",
        "-metadata:s:s:0", "language=eng", "-map_metadata", "-1",
        str(path),
    ]  # fmt: skip
    subprocess.run(arguments, check=True, timeout=180)  # noqa: S603  (fixed argument list)
    srt.unlink()
    return path
