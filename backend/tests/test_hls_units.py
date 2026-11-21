"""Pure parts of conversion: playlists, FFmpeg arguments, cue merging, codec names."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.media.capabilities import direct_play
from app.media.formats import format_for
from app.media.gateway import GatewayTarget, MediaGateway
from app.media.hls import (
    PROFILES,
    ffmpeg_arguments,
    media_playlist,
    merge_webvtt,
    parse_segment_name,
    profiles_for,
    segment_count,
)
from app.media.probe import AudioStream, MediaInfo, VideoStream


def test_playlist_covers_the_duration_on_a_fixed_grid() -> None:
    text = media_playlist(40.0, 6, 3, "tok")
    lengths = [float(line[8:-1]) for line in text.splitlines() if line.startswith("#EXTINF:")]
    assert lengths == [6, 6, 6, 6, 6, 6, 4]
    assert "segments/g3-00006.ts?token=tok" in text
    assert text.rstrip().endswith("#EXT-X-ENDLIST")
    assert segment_count(36.0, 6) == 6
    assert segment_count(0.5, 6) == 1


def test_segment_names_are_strict() -> None:
    assert parse_segment_name("g12-00042.ts") == (12, 42)
    for bad in ["../g1-00000.ts", "g1-00000.ts.tmp", "g1-0.ts", "x1-00000.ts", "g1-00000.m3u8"]:
        assert parse_segment_name(bad) is None


def test_profiles_never_upscale() -> None:
    assert [p.id for p in profiles_for(1080)] == ["1080p", "720p", "480p"]
    assert [p.id for p in profiles_for(720)] == ["720p", "480p"]
    assert [p.id for p in profiles_for(240)] == ["480p"]  # the smallest still applies


def test_a_widescreen_source_still_offers_the_largest_profile() -> None:
    """A 2.39:1 "1080p" release is stored 1920x804, and must not lose 1080p for it."""
    assert [p.id for p in profiles_for(804)] == ["1080p", "720p", "480p"]
    assert [p.id for p in profiles_for(576)] == ["720p", "480p"]
    # Offering it changes nothing about upscaling: the filter clamps to the source.
    arguments = ffmpeg_arguments(
        ffmpeg="ffmpeg",
        input_url="http://127.0.0.1:1/x",
        directory=Path("/tmp"),  # noqa: S108 - not written to; only the arguments are read
        profile=PROFILES["1080p"],
        generation=1,
        start_index=0,
        segment_seconds=6,
        audio_stream=None,
        subtitle_streams=[],
        preset="veryfast",
        threads=0,
    )
    assert "scale=-2:trunc(min(1080\\,ih)/2)*2" in arguments


def test_the_profile_list_can_be_capped() -> None:
    assert [p.id for p in profiles_for(1080, "720p")] == ["720p", "480p"]
    assert [p.id for p in profiles_for(804, "720p")] == ["720p", "480p"]
    assert [p.id for p in profiles_for(None, "480p")] == ["480p"]
    assert [p.id for p in profiles_for(240, "480p")] == ["480p"]


def test_ffmpeg_arguments_allow_only_loopback_http_input(tmp_path: Path) -> None:
    arguments = ffmpeg_arguments(
        ffmpeg="ffmpeg",
        input_url="http://127.0.0.1:5000/key",
        directory=tmp_path,
        profile=PROFILES["720p"],
        generation=2,
        start_index=5,
        segment_seconds=6,
        audio_stream=1,
        subtitle_streams=[0],
        preset="veryfast",
        threads=2,
    )
    assert arguments[arguments.index("-protocol_whitelist") + 1] == "http,tcp"
    assert arguments[arguments.index("-ss") + 1] == "30"
    assert arguments[arguments.index("-start_number") + 1] == "5"
    assert "0:a:1?" in arguments
    assert str(tmp_path / "g2-%05d.ts") in arguments
    assert str(tmp_path / "sub-0-r00005.vtt") in arguments
    assert all(isinstance(a, str) for a in arguments)


def test_merging_cues_removes_overlap_and_unsafe_lines() -> None:
    run_a = "WEBVTT\n\n00:01.000 --> 00:03.000\nOne\n\n00:20.000 --> 00:22.000\nTwo\n"
    run_b = (
        "WEBVTT\n\n00:20.000 --> 00:22.000\nTwo\n\n"
        "01:00:33.000 --> 01:00:35.000 line:90%\nThree\n00:00.000 --> 00:01.000\n"
    )
    merged = merge_webvtt([run_b, run_a])
    assert merged.startswith("WEBVTT\n\n")
    assert merged.count("Two") == 1
    assert merged.index("One") < merged.index("Two") < merged.index("Three")
    assert "line:90%" in merged
    assert merged.count("-->") == 3  # the injected timing line inside a payload is gone
    assert merge_webvtt([]) == "WEBVTT\n\n"


def info(video: VideoStream | None, *audio: AudioStream) -> MediaInfo:
    return MediaInfo(duration=10, container="x", video=video, audio=tuple(audio))


def track(codec: str, profile: str | None = None, default: bool = True) -> AudioStream:
    return AudioStream(1, codec, "eng", None, 2, default, profile)


@pytest.mark.parametrize(
    ("video", "audio", "name", "mime"),
    [
        (VideoStream("h264", 1920, 1080, 24, "High", 41, "yuv420p"), track("aac", "LC"),
         "a.mp4", 'video/mp4; codecs="avc1.640029, mp4a.40.2"'),
        (VideoStream("h264", 640, 360, 24, "Constrained Baseline", 30, "yuv420p"), track("mp3"),
         "a.m4v", 'video/mp4; codecs="avc1.42e01e, mp4a.6b"'),
        (VideoStream("vp9", 1280, 720, 30, "Profile 0", None, "yuv420p"), track("opus"),
         "a.webm", 'video/webm; codecs="vp09.00.40.08, opus"'),
        (VideoStream("hevc", 3840, 2160, 24, "Main 10", 153, "yuv420p10le"), track("eac3"),
         "a.mkv", 'video/x-matroska; codecs="hvc1.2.4.L153.B0, ec-3"'),
    ],
)  # fmt: skip
def test_direct_play_types(video: VideoStream, audio: AudioStream, name: str, mime: str) -> None:
    assert direct_play(info(video, audio), format_for(name)).mime == mime


def test_codecs_no_browser_plays_explain_themselves() -> None:
    divx = direct_play(info(VideoStream("mpeg4", 640, 360, 24), track("mp3")), format_for("a.mkv"))
    assert divx.mime is None and "MPEG-4 Part 2" in (divx.reason or "")
    dts = direct_play(
        info(VideoStream("h264", 640, 360, 24, "High", 30), track("dts")), format_for("a.mkv")
    )
    assert dts.mime is None and "DTS" in (dts.reason or "")
    avi = direct_play(info(VideoStream("h264", 640, 360, 24)), format_for("a.avi"))
    assert avi.mime is None
    # The default audio track is the one that counts.
    mixed = info(
        VideoStream("h264", 640, 360, 24, "High", 30),
        track("dts", default=False),
        track("aac", "LC", default=True),
    )
    assert (
        direct_play(mixed, format_for("a.mp4")).mime == 'video/mp4; codecs="avc1.64001e, mp4a.40.2"'
    )


async def request(port: int, raw: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(raw)
    await writer.drain()
    data = await reader.read()
    writer.close()
    return data


async def test_gateway_serves_ranges_for_registered_keys_only() -> None:
    payload = bytes(range(256)) * 4
    seen: list[int] = []

    async def read(offset: int, length: int, _timeout: float) -> bytes:
        return payload[offset : offset + length]

    async def on_read(position: int) -> None:
        seen.append(position)

    gateway = MediaGateway()
    await gateway.start()
    try:
        key, url = gateway.register(
            GatewayTarget(len(payload), "video/x-matroska", read, on_read, lambda: True)
        )
        assert url.startswith("http://127.0.0.1:")
        port = int(url.split(":")[2].split("/")[0])
        ok = await request(port, f"GET /{key} HTTP/1.1\r\nRange: bytes=10-19\r\n\r\n".encode())
        head, body = ok.split(b"\r\n\r\n", 1)
        assert head.startswith(b"HTTP/1.1 206")
        assert b"Content-Range: bytes 10-19/1024" in head
        assert body == payload[10:20]
        assert seen[0] == 10

        open_ended = await request(
            port, f"GET /{key} HTTP/1.1\r\nRange: bytes=1000-\r\n\r\n".encode()
        )
        assert open_ended.split(b"\r\n\r\n", 1)[1] == payload[1000:]

        bad_range = await request(
            port, f"GET /{key} HTTP/1.1\r\nRange: bytes=5000-\r\n\r\n".encode()
        )
        assert bad_range.startswith(b"HTTP/1.1 416")
        unknown = await request(port, b"GET /guess HTTP/1.1\r\n\r\n")
        assert unknown.startswith(b"HTTP/1.1 404")
        post = await request(port, f"POST /{key} HTTP/1.1\r\n\r\n".encode())
        assert post.startswith(b"HTTP/1.1 405")
        gateway.unregister(key)
        gone = await request(port, f"GET /{key} HTTP/1.1\r\n\r\n".encode())
        assert gone.startswith(b"HTTP/1.1 404")
    finally:
        await gateway.stop()


async def test_gateway_stops_quietly_when_the_reader_hangs_up(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = b"x" * (2 * 1024 * 1024)

    async def read(offset: int, length: int, _timeout: float) -> bytes:
        await asyncio.sleep(0.01)
        return payload[offset : offset + length]

    async def on_read(_position: int) -> None:
        return None

    gateway = MediaGateway()
    await gateway.start()
    try:
        key, url = gateway.register(
            GatewayTarget(len(payload), "video/x-matroska", read, on_read, lambda: True)
        )
        port = int(url.split(":")[2].split("/")[0])
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"GET /{key} HTTP/1.1\r\n\r\n".encode())
        await writer.drain()
        await reader.readuntil(b"\r\n\r\n")
        await reader.read(1024)
        writer.close()  # like FFmpeg seeking elsewhere
        await asyncio.sleep(0.3)
        assert "gateway_request_failed" not in caplog.text
    finally:
        await gateway.stop()
