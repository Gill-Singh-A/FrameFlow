"""What a browser must support to play a file directly, as a MIME type with codecs.

The server cannot know what the viewer's browser plays, so it describes the file in
the form `HTMLMediaElement.canPlayType` understands, and the player asks the browser.
When a codec has no such name (MPEG-4 Part 2, WMV, MPEG-2), no browser plays it and
the answer is simply that conversion is needed.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.media.formats import Format
from app.media.probe import AudioStream, MediaInfo, VideoStream

_CONTAINERS = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mov": "video/mp4",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
    "ogv": "video/ogg",
}

_H264_PROFILES = {
    "baseline": "4200",
    "constrained baseline": "42e0",
    "main": "4d00",
    "extended": "5800",
    "high": "6400",
    "high 10": "6e00",
    "high 4:2:2": "7a00",
    "high 4:4:4 predictive": "f400",
}

_NAMES = {
    "mpeg4": "MPEG-4 Part 2 (DivX/Xvid)",
    "msmpeg4v3": "Microsoft MPEG-4",
    "wmv1": "Windows Media Video",
    "wmv2": "Windows Media Video",
    "wmv3": "Windows Media Video",
    "vc1": "VC-1",
    "mpeg2video": "MPEG-2",
    "mpeg1video": "MPEG-1",
    "truehd": "Dolby TrueHD",
    "dts": "DTS",
    "wmav2": "Windows Media Audio",
    "pcm_s16le": "PCM",
}


@dataclass(frozen=True, slots=True)
class DirectPlay:
    """`mime` is for canPlayType; when it is None, `reason` says why no browser can."""

    mime: str | None
    reason: str | None


def _bit_depth(pix_fmt: str | None) -> int:
    return 10 if pix_fmt and ("10" in pix_fmt or "12" in pix_fmt) else 8


def video_codec(video: VideoStream) -> str | None:
    codec = video.codec
    if codec == "h264":
        profile = _H264_PROFILES.get((video.profile or "high").casefold())
        if profile is None:
            return None
        level = video.level if video.level and 0 < video.level < 100 else 40
        return f"avc1.{profile}{level:02x}"
    if codec == "hevc":
        main10 = (video.profile or "").casefold() == "main 10" or _bit_depth(video.pix_fmt) == 10
        level = video.level if video.level and video.level > 0 else 120
        return f"hvc1.{'2.4' if main10 else '1.6'}.L{level}.B0"
    if codec == "vp9":
        depth = _bit_depth(video.pix_fmt)
        return f"vp09.{'02' if depth == 10 else '00'}.40.{depth:02d}"
    if codec == "av1":
        return f"av01.0.08M.{_bit_depth(video.pix_fmt):02d}"
    if codec in {"vp8", "theora"}:
        return codec
    return None


def audio_codec(audio: AudioStream) -> str | None:
    codec = audio.codec
    if codec == "aac":
        return "mp4a.40.5" if (audio.profile or "").startswith("HE") else "mp4a.40.2"
    return {
        "mp3": "mp4a.6b",
        "opus": "opus",
        "vorbis": "vorbis",
        "flac": "flac",
        "ac3": "ac-3",
        "eac3": "ec-3",
    }.get(codec)


def direct_play(info: MediaInfo, media_format: Format) -> DirectPlay:
    container = _CONTAINERS.get(media_format.extension)
    if container is None:
        return DirectPlay(None, "Browsers can't open this container.")
    codecs: list[str] = []
    if info.video:
        name = video_codec(info.video)
        if name is None:
            label = _NAMES.get(info.video.codec, info.video.codec)
            return DirectPlay(None, f"Browsers can't decode {label} video.")
        codecs.append(name)
    # The browser plays the default (or first) audio track; others need conversion.
    audio = next((a for a in info.audio if a.default), info.audio[0] if info.audio else None)
    if audio:
        name = audio_codec(audio)
        if name is None:
            label = _NAMES.get(audio.codec, audio.codec)
            return DirectPlay(None, f"Browsers can't decode {label} audio.")
        codecs.append(name)
    if not codecs:
        return DirectPlay(container, None)
    return DirectPlay(f'{container}; codecs="{", ".join(codecs)}"', None)
