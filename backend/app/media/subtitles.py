"""External subtitles: matching them to a video and converting them to WebVTT.

Subtitle files come from torrents, so they are hostile input. Conversion runs FFmpeg
with the input format forced and only the `pipe` protocol allowed: without that,
format detection could treat a "subtitle" as a playlist and make FFmpeg fetch URLs.
Browsers render WebVTT cue text as text, so markup in a subtitle cannot run.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.domain.filenames import parse_release_path

MAX_SUBTITLE_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_BYTES = 10 * 1024 * 1024
CONVERT_TIMEOUT_SECONDS = 15.0
FORMATS = {".srt": "srt", ".ass": "ass", ".ssa": "ass", ".vtt": "webvtt"}

LANGUAGES = {
    "en": "English", "eng": "English", "english": "English",
    "es": "Spanish", "spa": "Spanish", "spanish": "Spanish", "español": "Spanish",
    "fr": "French", "fre": "French", "fra": "French", "french": "French",
    "de": "German", "ger": "German", "deu": "German", "german": "German",
    "it": "Italian", "ita": "Italian", "italian": "Italian",
    "pt": "Portuguese", "por": "Portuguese", "portuguese": "Portuguese",
    "nl": "Dutch", "dut": "Dutch", "nld": "Dutch", "dutch": "Dutch",
    "ru": "Russian", "rus": "Russian", "russian": "Russian",
    "ja": "Japanese", "jpn": "Japanese", "japanese": "Japanese",
    "ko": "Korean", "kor": "Korean", "korean": "Korean",
    "zh": "Chinese", "chi": "Chinese", "zho": "Chinese", "chinese": "Chinese",
    "hi": "Hindi", "hin": "Hindi", "hindi": "Hindi",
    "ar": "Arabic", "ara": "Arabic", "arabic": "Arabic",
    "sv": "Swedish", "swe": "Swedish", "swedish": "Swedish",
    "pl": "Polish", "pol": "Polish", "polish": "Polish",
    "tr": "Turkish", "tur": "Turkish", "turkish": "Turkish",
}  # fmt: skip
ISO_CODES = {name: code for code, name in LANGUAGES.items() if len(code) == 2}
_TOKEN = re.compile(r"[._\-\s\[\]()]+")


class SubtitleError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ExternalSubtitle:
    id: str
    file_index: int
    path: str
    language: str | None  # ISO 639-1
    label: str
    format: str


def language_of(path: str) -> tuple[str | None, str | None]:
    """A language from tokens such as `Film.en.srt`, `eng.srt`, or `English.srt`."""
    tokens = [t.casefold() for t in _TOKEN.split(PurePosixPath(path).stem) if t]
    for token in reversed(tokens):
        if token in LANGUAGES:
            name = LANGUAGES[token]
            return ISO_CODES.get(name), name
    return None, None


def subtitle_id(file_index: int) -> str:
    return hashlib.sha256(f"external:{file_index}".encode()).hexdigest()[:12]


def match_subtitles(
    video_path: str, candidates: list[tuple[int, str]], limit: int = 30
) -> list[ExternalSubtitle]:
    """External subtitles that belong to a video.

    In an episode pack, a subtitle naming an episode must name the same one. A video
    with no episode number takes every subtitle file in the torrent.
    """
    video = parse_release_path(video_path)
    matched: list[ExternalSubtitle] = []
    for index, path in candidates:
        extension = PurePosixPath(path).suffix.casefold()
        if extension not in FORMATS:
            continue
        parsed = parse_release_path(path)
        if (
            video.episode is not None
            and parsed.episode is not None
            and ((parsed.season, parsed.episode) != (video.season, video.episode))
        ):
            continue
        code, name = language_of(path)
        label = name or PurePosixPath(path).stem[:60]
        matched.append(
            ExternalSubtitle(subtitle_id(index), index, path, code, label, FORMATS[extension])
        )
    matched.sort(key=lambda s: (s.language is None, s.label, s.path))
    return matched[:limit]


def _as_utf8(data: bytes) -> bytes:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        # Older subtitles are often Windows-1252; there is no reliable way to know.
        return data.decode("cp1252", "replace").encode("utf-8")
    return data


async def to_webvtt(ffmpeg: str, data: bytes, source_format: str) -> str:
    if len(data) > MAX_SUBTITLE_BYTES:
        raise SubtitleError("The subtitle file is too large.")
    if source_format not in set(FORMATS.values()):
        raise SubtitleError("That subtitle format is not supported.")
    arguments = [
        ffmpeg, "-v", "error", "-nostdin",
        "-protocol_whitelist", "pipe",
        "-f", source_format, "-i", "pipe:0",
        "-f", "webvtt", "pipe:1",
    ]  # fmt: skip
    try:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise SubtitleError("FFmpeg is not available.") from exc
    try:
        output, _ = await asyncio.wait_for(
            process.communicate(_as_utf8(data)), CONVERT_TIMEOUT_SECONDS
        )
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise SubtitleError("Converting the subtitles took too long.") from exc
    if process.returncode != 0 or len(output) > MAX_OUTPUT_BYTES:
        raise SubtitleError("These subtitles could not be read.")
    text = output.decode("utf-8", "replace")
    if not text.startswith("WEBVTT"):
        raise SubtitleError("These subtitles could not be read.")
    return text
