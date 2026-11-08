"""Stream discovery with ffprobe, run on FrameFlow's own cache file.

Only a path the torrent engine resolved inside the cache reaches ffprobe, always as
an argument array with the `file` protocol alone, so nothing it reads can make it
open a URL.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

PROBE_TIMEOUT_SECONDS = 20.0
MAX_OUTPUT_BYTES = 1024 * 1024
TEXT_SUBTITLE_CODECS = frozenset({"subrip", "ass", "ssa", "webvtt", "mov_text", "text"})


@dataclass(frozen=True, slots=True)
class VideoStream:
    codec: str
    width: int | None
    height: int | None
    frame_rate: float | None
    profile: str | None = None
    level: int | None = None
    pix_fmt: str | None = None


@dataclass(frozen=True, slots=True)
class AudioStream:
    index: int
    codec: str
    language: str | None
    title: str | None
    channels: int | None
    default: bool
    profile: str | None = None


@dataclass(frozen=True, slots=True)
class EmbeddedSubtitle:
    index: int
    codec: str
    language: str | None
    title: str | None
    forced: bool
    text_based: bool


@dataclass(frozen=True, slots=True)
class MediaInfo:
    duration: float | None
    container: str | None
    video: VideoStream | None
    audio: tuple[AudioStream, ...] = field(default_factory=tuple)
    subtitles: tuple[EmbeddedSubtitle, ...] = field(default_factory=tuple)


class ProbeError(Exception):
    pass


def _text(value: Any, limit: int = 120) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _rate(value: Any) -> float | None:
    try:
        rate = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
    return round(float(rate), 3) if 0 < rate < 1000 else None


def parse_probe(payload: Any) -> MediaInfo:
    if not isinstance(payload, dict):
        raise ProbeError("ffprobe returned no result")
    streams = [s for s in payload.get("streams") or [] if isinstance(s, dict)]
    raw_format = payload.get("format")
    fmt: dict[str, Any] = raw_format if isinstance(raw_format, dict) else {}
    video = next(
        (
            VideoStream(
                codec=_text(s.get("codec_name"), 32) or "unknown",
                width=s.get("width") if isinstance(s.get("width"), int) else None,
                height=s.get("height") if isinstance(s.get("height"), int) else None,
                frame_rate=_rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate")),
                profile=_text(s.get("profile"), 40),
                level=s.get("level") if isinstance(s.get("level"), int) else None,
                pix_fmt=_text(s.get("pix_fmt"), 32),
            )
            for s in streams
            if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    audio: list[AudioStream] = []
    subtitles: list[EmbeddedSubtitle] = []
    for s in streams:
        raw_tags, raw_disposition, raw_index = s.get("tags"), s.get("disposition"), s.get("index")
        tags: dict[str, Any] = raw_tags if isinstance(raw_tags, dict) else {}
        disposition: dict[str, Any] = raw_disposition if isinstance(raw_disposition, dict) else {}
        index: int = raw_index if isinstance(raw_index, int) else -1
        codec = _text(s.get("codec_name"), 32) or "unknown"
        if s.get("codec_type") == "audio":
            audio.append(
                AudioStream(
                    index=index,
                    codec=codec,
                    language=_text(tags.get("language"), 8),
                    title=_text(tags.get("title")),
                    channels=s.get("channels") if isinstance(s.get("channels"), int) else None,
                    default=bool(disposition.get("default")),
                    profile=_text(s.get("profile"), 40),
                )
            )
        elif s.get("codec_type") == "subtitle":
            subtitles.append(
                EmbeddedSubtitle(
                    index=index,
                    codec=codec,
                    language=_text(tags.get("language"), 8),
                    title=_text(tags.get("title")),
                    forced=bool(disposition.get("forced")),
                    text_based=codec in TEXT_SUBTITLE_CODECS,
                )
            )
    return MediaInfo(
        duration=_number(fmt.get("duration")),
        container=_text(fmt.get("format_name"), 64),
        video=video,
        audio=tuple(audio),
        subtitles=tuple(subtitles),
    )


async def probe_file(ffprobe: str, path: str) -> MediaInfo:
    arguments = [
        ffprobe, "-v", "error",
        "-protocol_whitelist", "file",
        "-probesize", "5000000", "-analyzeduration", "5000000",
        "-print_format", "json", "-show_format", "-show_streams",
        f"file:{path}",
    ]  # fmt: skip
    try:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise ProbeError("ffprobe is not available") from exc

    async def read_all() -> bytes:
        # read(n) returns what is available so far, so collect until end of output.
        assert process.stdout is not None
        output = bytearray()
        while chunk := await process.stdout.read(64 * 1024):
            output += chunk
            if len(output) > MAX_OUTPUT_BYTES:
                process.kill()
                break
        await process.wait()
        return bytes(output)

    try:
        output = await asyncio.wait_for(read_all(), PROBE_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise ProbeError("ffprobe timed out") from exc
    if len(output) > MAX_OUTPUT_BYTES or process.returncode != 0:
        raise ProbeError("ffprobe could not read the file")
    try:
        return parse_probe(json.loads(output))
    except ValueError as exc:
        raise ProbeError("ffprobe returned unreadable output") from exc
