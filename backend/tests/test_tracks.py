from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.media.probe import ProbeError, parse_probe, probe_file
from app.media.subtitles import (
    MAX_SUBTITLE_BYTES,
    SubtitleError,
    language_of,
    match_subtitles,
    to_webvtt,
)
from tests.media_fixtures import ASS, SRT, make_tracks_clip

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


@pytest.mark.parametrize(
    ("path", "code", "name"),
    [
        ("Film.2001.en.srt", "en", "English"),
        ("Subs/Film.eng.srt", "en", "English"),
        ("Film.French.ass", "fr", "French"),
        ("Subs/Spanish.srt", "es", "Spanish"),
        ("Film.srt", None, None),
        ("Film.2001.forced.srt", None, None),
    ],
)
def test_language_of(path: str, code: str | None, name: str | None) -> None:
    assert language_of(path) == (code, name)


def test_match_subtitles_keeps_episodes_apart_and_ignores_other_files() -> None:
    files = [
        (1, "Show/Show.S01E01.en.srt"),
        (2, "Show/Show.S01E02.en.srt"),
        (3, "Show/notes.txt"),
        (4, "Show/Subs/English.srt"),
    ]
    matched = match_subtitles("Show/Show.S01E02.mkv", files)
    assert {m.file_index for m in matched} == {2, 4}
    assert all(m.language == "en" for m in matched)
    assert len({m.id for m in matched}) == 2


def test_movie_takes_every_subtitle() -> None:
    files = [(1, "Film/a.srt"), (2, "Film/b.fr.vtt"), (3, "Film/c.ssa")]
    matched = match_subtitles("Film/Film.mkv", files)
    assert [m.format for m in matched] == ["webvtt", "srt", "ass"]  # languages first


async def test_srt_becomes_webvtt_without_markup_that_can_run() -> None:
    text = await to_webvtt(FFMPEG, SRT.encode(), "srt")
    assert text.startswith("WEBVTT")
    assert "00:01.000 --> 00:03.500" in text
    assert "<script>" not in text
    assert "Second line" in text


async def test_ass_becomes_webvtt() -> None:
    text = await to_webvtt(FFMPEG, ASS.encode(), "ass")
    assert "00:02.000 --> 00:04.000" in text
    assert "Bonjour" in text


async def test_windows_1252_subtitles_are_decoded() -> None:
    data = "1\r\n00:00:01,000 --> 00:00:02,000\r\nCaf\xe9\r\n".encode("cp1252")
    assert "Café" in await to_webvtt(FFMPEG, data, "srt")


async def test_a_playlist_disguised_as_subtitles_fetches_nothing() -> None:
    data = b"#EXTM3U\n#EXTINF:1,\nhttp://169.254.169.254/latest/meta-data\n"
    text = await to_webvtt(FFMPEG, data, "srt")
    assert "169.254" not in text  # parsed as (empty) subtitles, never as a playlist


@pytest.mark.parametrize(
    ("data", "fmt"),
    [(b"x" * (MAX_SUBTITLE_BYTES + 1), "srt"), (b"anything", "hls")],
)
async def test_bad_subtitles_are_refused(data: bytes, fmt: str) -> None:
    with pytest.raises(SubtitleError):
        await to_webvtt(FFMPEG, data, fmt)


async def test_binary_junk_yields_no_cues() -> None:
    text = await to_webvtt(FFMPEG, b"\x00\xff" * 50, "srt")
    assert text.strip() == "WEBVTT"


def test_parse_probe_tolerates_hostile_output() -> None:
    info = parse_probe(
        {
            "format": {"duration": "nan", "format_name": 5},
            "streams": [
                "junk",
                {"codec_type": "video", "codec_name": "h264", "avg_frame_rate": "24000/0"},
                {"codec_type": "audio", "index": "1", "tags": "x", "channels": "two"},
                {"codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "index": 3},
                {"codec_type": "video", "disposition": {"attached_pic": 1}},
            ],
        }
    )
    assert info.duration is None
    assert info.video is not None and info.video.frame_rate is None
    assert info.audio[0].index == -1 and info.audio[0].channels is None
    assert info.subtitles[0].text_based is False
    with pytest.raises(ProbeError):
        parse_probe("nope")


async def test_probe_finds_tracks_in_a_real_file(tmp_path: Path) -> None:
    clip = make_tracks_clip(tmp_path / "clip.mkv")
    info = await probe_file(FFPROBE, str(clip))
    assert info.duration == pytest.approx(20, abs=0.5)
    assert info.video is not None and (info.video.width, info.video.height) == (320, 180)
    assert info.video.frame_rate == 24
    assert [(a.language, a.title) for a in info.audio] == [("eng", None), ("fra", "Commentary")]
    assert [(s.codec, s.language, s.text_based) for s in info.subtitles] == [
        ("subrip", "eng", True)
    ]


async def test_probe_reads_only_files(tmp_path: Path) -> None:
    with pytest.raises(ProbeError):
        await probe_file(FFPROBE, "http://127.0.0.1:9/x.mkv")  # becomes file:http://...
    with pytest.raises(ProbeError):
        await probe_file(FFPROBE, str(tmp_path / "missing.mkv"))
