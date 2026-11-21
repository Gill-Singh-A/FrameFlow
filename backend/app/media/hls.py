"""HLS conversion: profiles, FFmpeg arguments, playlists, and subtitle merging.

Pure functions only. The transcoder that runs FFmpeg lives in `transcoder.py`.

Segments sit on a fixed grid: segment *n* always starts at n times the segment length, with
a keyframe forced at each boundary. That lets FrameFlow publish the whole playlist up
front from the probed duration, and restart FFmpeg at any segment when the viewer
seeks, without the new segments disagreeing with the old ones. Timestamps are copied
from the input so restarted runs line up on the same timeline.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ProfileId = Literal["1080p", "720p", "480p"]
SEGMENT_NAME = re.compile(r"^g(\d{1,4})-(\d{5})\.ts$")
MAX_VTT_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Profile:
    id: ProfileId
    label: str
    height: int
    crf: int
    video_kbps: int  # a cap, so a hard scene cannot outrun the viewer's connection
    audio_kbps: int
    codecs: str


PROFILES: dict[str, Profile] = {
    "1080p": Profile("1080p", "1080p", 1080, 22, 8000, 192, "avc1.640028,mp4a.40.2"),
    "720p": Profile("720p", "720p", 720, 23, 4000, 160, "avc1.64001f,mp4a.40.2"),
    "480p": Profile("480p", "480p", 480, 24, 1600, 128, "avc1.64001e,mp4a.40.2"),
}


def profiles_for(source_height: int | None, limit: ProfileId = "1080p") -> list[Profile]:
    """Profiles worth offering for a source this tall, largest first.

    No profile upscales: `ffmpeg_arguments` clamps the output to `min(height, ih)`.
    The only reason to leave one out is that it would produce the same picture as a
    smaller one. So every profile that really scales the source down is offered, plus
    the smallest one that reaches it unscaled.

    That last part is what widescreen releases need. A 2.39:1 "1080p" file is stored
    1920x804, and testing 1080 against 804 alone hid the 1080p profile, so a source
    at native height could only be converted down to 720. Its 1080p entry now
    converts at 1920x804, with the bitrate ceiling the larger profile carries.

    `limit` caps the list for a machine that cannot afford the larger encodes.
    """
    allowed = [p for p in PROFILES.values() if p.height <= PROFILES[limit].height]
    if source_height is None:
        return allowed
    smaller = [p for p in allowed if p.height < source_height]
    native = next((p for p in reversed(allowed) if p.height >= source_height), None)
    return ([native] if native else []) + smaller or [allowed[-1]]


def segment_count(duration: float, segment_seconds: int) -> int:
    return max(math.ceil(duration / segment_seconds - 1e-6), 1)


def segment_name(generation: int, index: int) -> str:
    return f"g{generation}-{index:05d}.ts"


def parse_segment_name(name: str) -> tuple[int, int] | None:
    match = SEGMENT_NAME.match(name)
    return (int(match[1]), int(match[2])) if match else None


def media_playlist(duration: float, segment_seconds: int, generation: int, token: str) -> str:
    count = segment_count(duration, segment_seconds)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{segment_seconds}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    for index in range(count):
        length = min(segment_seconds, duration - index * segment_seconds)
        lines.append(f"#EXTINF:{max(length, 0.001):.3f},")
        lines.append(f"segments/{segment_name(generation, index)}?token={token}")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def master_playlist(
    profile: Profile, width: int | None, height: int | None, generation: int, token: str
) -> str:
    bandwidth = (profile.video_kbps + profile.audio_kbps) * 1000
    attributes = [f"BANDWIDTH={bandwidth}", f'CODECS="{profile.codecs}"']
    if width and height:
        scale = min(profile.height / height, 1.0)
        out_height = int(height * scale) // 2 * 2
        out_width = int(width * scale) // 2 * 2
        attributes.append(f"RESOLUTION={out_width}x{out_height}")
    return (
        "#EXTM3U\n"
        f"#EXT-X-STREAM-INF:{','.join(attributes)}\n"
        f"media.m3u8?token={token}&g={generation}\n"
    )


def subtitle_file(directory: Path, stream: int, start_index: int) -> Path:
    return directory / f"sub-{stream}-r{start_index:05d}.vtt"


def ffmpeg_arguments(
    *,
    ffmpeg: str,
    input_url: str,
    directory: Path,
    profile: Profile,
    generation: int,
    start_index: int,
    segment_seconds: int,
    audio_stream: int | None,
    subtitle_streams: list[int],
    preset: str,
    threads: int,
) -> list[str]:
    """One run, from a segment boundary to the end of the file.

    Every value here comes from FrameFlow itself: the loopback gateway URL, the session's
    own directory, and validated integers. Nothing from the torrent reaches the
    command line, and only the http and tcp protocols are allowed for input.
    """
    start = start_index * segment_seconds
    height = f"trunc(min({profile.height}\\,ih)/2)*2"
    # A keyframe at the first frame of each segment period, measured on the copied
    # (absolute) timestamps, so every run cuts at the same places.
    keyframes = (
        f"expr:if(isnan(prev_forced_t),1,"
        f"gte(floor(t/{segment_seconds}),floor(prev_forced_t/{segment_seconds})+1))"
    )
    arguments = [
        ffmpeg, "-nostdin", "-hide_banner", "-v", "error",
        "-protocol_whitelist", "http,tcp",
        "-ss", str(start),
        "-i", input_url,
        "-copyts", "-start_at_zero",
        "-map", "0:v:0",
        *(["-map", f"0:a:{audio_stream}?"] if audio_stream is not None else ["-an"]),
        "-c:v", "libx264", "-preset", preset, "-crf", str(profile.crf),
        "-maxrate", f"{profile.video_kbps}k", "-bufsize", f"{profile.video_kbps * 2}k",
        "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-vf", f"scale=-2:{height}",
        "-force_key_frames", keyframes,
        "-threads", str(threads),
        *(
            ["-c:a", "aac", "-ac", "2", "-b:a", f"{profile.audio_kbps}k"]
            if audio_stream is not None
            else []
        ),
        "-max_muxing_queue_size", "1024",
        "-muxdelay", "0", "-muxpreload", "0",
        "-f", "hls",
        "-hls_time", str(segment_seconds),
        "-hls_list_size", "0",
        "-hls_segment_type", "mpegts",
        "-start_number", str(start_index),
        "-hls_flags", "temp_file+independent_segments",
        "-hls_segment_filename", str(directory / f"g{generation}-%05d.ts"),
        str(directory / f"run-g{generation}-{start_index:05d}.m3u8"),
    ]  # fmt: skip
    for stream in subtitle_streams:
        arguments += [
            "-map", f"0:s:{stream}", "-c:s", "webvtt",
            "-flush_packets", "1", "-f", "webvtt",
            str(subtitle_file(directory, stream, start_index)),
        ]  # fmt: skip
    return arguments


# --- WebVTT merging -------------------------------------------------------------

_TIMING = re.compile(r"^((?:\d+:)?\d{2}:\d{2}\.\d{3})\s+-->\s+((?:\d+:)?\d{2}:\d{2}\.\d{3})(.*)$")


def _seconds(stamp: str) -> float:
    parts = stamp.split(":")
    value = 0.0
    for part in parts:
        value = value * 60 + float(part)
    return value


def merge_webvtt(texts: list[str]) -> str:
    """Joins the cues several FFmpeg runs extracted, without duplicates, in time order.

    Each run starts at a different place, so runs overlap. The cue text comes from the
    video file and is untrusted: it is kept as cue payload only, and lines that could
    be read as timing lines are dropped. A browser renders cue text, never runs it.
    """
    cues: dict[tuple[str, str], float] = {}
    total = 0
    for text in texts:
        for block in re.split(r"\r?\n\r?\n", text.replace("﻿", "")):
            lines = [line for line in block.splitlines() if line.strip()]
            timing_at = next((i for i, line in enumerate(lines) if _TIMING.match(line)), None)
            if timing_at is None:
                continue
            match = _TIMING.match(lines[timing_at])
            assert match is not None
            payload = "\n".join(line for line in lines[timing_at + 1 :] if "-->" not in line)
            if not payload:
                continue
            start, end, settings = match[1], match[2], match[3].strip()
            timing = f"{start} --> {end}" + (f" {settings}" if settings else "")
            key = (timing, payload)
            if key in cues:
                continue
            total += len(timing) + len(payload)
            if total > MAX_VTT_BYTES:
                break
            cues[key] = _seconds(start)
    ordered = sorted(cues.items(), key=lambda item: item[1])
    body = "\n\n".join(f"{timing}\n{payload}" for (timing, payload), _ in ordered)
    return "WEBVTT\n\n" + body + ("\n" if body else "")
