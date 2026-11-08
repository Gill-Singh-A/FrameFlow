"""Builds the playback fixture and serves it as an HTTP web seed, for Playwright only.

The video is a synthetic FFmpeg test pattern. The torrent lists this server as a web
seed (BEP 19), so the real libtorrent engine downloads it piece by piece on demand.
Run from backend/ with `uv run python ../frontend/e2e/web-seed.py`.
"""

from __future__ import annotations

import http.server
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

import libtorrent as lt

PORT = int(os.environ.get("WEB_SEED_PORT", "9913"))
ROOT = Path(__file__).resolve().parent / ".fixtures"
CLIP = ROOT / "seed" / "FrameFlow.Test.Reel.2021.mp4"
TORRENT = ROOT / "frameflow-test-reel.torrent"
# The same film in a second, differently laid-out torrent, with English subtitles.
PACK_B = ROOT / "seed" / "FrameFlow.Test.Reel.B"
TORRENT_B = ROOT / "frameflow-test-reel-b.torrent"
# A season pack no browser plays directly: MPEG-4 Part 2 video, MP3 audio, and an
# embedded text subtitle, so it exercises conversion.
PACK_C = ROOT / "seed" / "Emberfall.S01"
TORRENT_C = ROOT / "emberfall-s01.torrent"
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def legacy_episode(path: Path, seconds: int, tone: int) -> None:
    if path.exists():
        return
    srt = path.with_suffix(".srt.tmp")
    srt.write_text(
        "".join(
            f"{n}\n00:00:{s:02d},000 --> 00:00:{s + 2:02d},000\nEpisode line at {s} seconds\n\n"
            for n, s in enumerate(range(1, seconds - 2, 3), start=1)
        )
    )
    subprocess.run(  # noqa: S603  (fixed arguments)
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
            "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000",
            "-f", "srt", "-i", str(srt), "-t", str(seconds),
            "-map", "0", "-map", "1", "-map", "2",
            "-c:v", "mpeg4", "-q:v", "5", "-g", "48", "-c:a", "libmp3lame", "-b:a", "96k",
            "-c:s", "srt", "-metadata:s:s:0", "language=eng", str(path),
        ],  # fmt: skip
        check=True,
    )
    srt.unlink()


def build() -> None:
    CLIP.parent.mkdir(parents=True, exist_ok=True)
    if not CLIP.exists():
        subprocess.run(  # noqa: S603  (fixed arguments)
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "90", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1500k",
                "-pix_fmt", "yuv420p", "-g", "48", "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", str(CLIP),
            ],  # fmt: skip
            check=True,
        )
    creator = lt.create_torrent(lt.list_files(str(CLIP)), 64 * 1024, lt.create_torrent.v1_only)
    creator.add_url_seed(f"http://127.0.0.1:{PORT}/")
    lt.set_piece_hashes(creator, str(CLIP.parent))
    TORRENT.write_bytes(lt.bencode(creator.generate()))

    PACK_B.mkdir(parents=True, exist_ok=True)
    copy = PACK_B / CLIP.name
    if not copy.exists():
        copy.write_bytes(CLIP.read_bytes())
    cues = "".join(
        f"{n}\n00:{s // 60:02d}:{s % 60:02d},000 --> 00:{(s + 4) // 60:02d}:{(s + 4) % 60:02d},000\n"
        f"Subtitle at {s} seconds\n\n"
        for n, s in enumerate(range(0, 90, 5), start=1)
    )
    (PACK_B / "FrameFlow.Test.Reel.2021.en.srt").write_text(cues)
    creator = lt.create_torrent(lt.list_files(str(PACK_B)), 128 * 1024, lt.create_torrent.v1_only)
    creator.add_url_seed(f"http://127.0.0.1:{PORT}/")
    lt.set_piece_hashes(creator, str(PACK_B.parent))
    TORRENT_B.write_bytes(lt.bencode(creator.generate()))

    PACK_C.mkdir(parents=True, exist_ok=True)
    legacy_episode(PACK_C / "Emberfall.S01E01.mkv", 24, 440)
    legacy_episode(PACK_C / "Emberfall.S01E02.mkv", 18, 660)
    creator = lt.create_torrent(lt.list_files(str(PACK_C)), 64 * 1024, lt.create_torrent.v1_only)
    creator.add_url_seed(f"http://127.0.0.1:{PORT}/")
    lt.set_piece_hashes(creator, str(PACK_C.parent))
    TORRENT_C.write_bytes(lt.bencode(creator.generate()))


class RangeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:
        seed = (ROOT / "seed").resolve()
        target = (seed / unquote(self.path.lstrip("/"))).resolve()
        if not target.is_relative_to(seed) or not target.is_file():
            self.send_error(404)
            return
        size = target.stat().st_size
        start, end = 0, size - 1
        match = RANGE.match(self.headers.get("Range", ""))
        if match:
            first, last = match.groups()
            start = int(first) if first else size - int(last)
            end = int(last) if first and last else size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with target.open("rb") as handle:
            handle.seek(start)
            self.wfile.write(handle.read(end - start + 1))


if __name__ == "__main__":
    build()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), RangeHandler)
    print(f"web seed on {PORT}", file=sys.stderr, flush=True)
    server.serve_forever()
