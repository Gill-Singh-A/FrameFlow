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
