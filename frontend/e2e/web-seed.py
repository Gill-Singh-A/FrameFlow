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

import libtorrent as lt

PORT = int(os.environ.get("WEB_SEED_PORT", "9913"))
ROOT = Path(__file__).resolve().parent / ".fixtures"
CLIP = ROOT / "seed" / "Lantern.Test.Reel.2021.mp4"
TORRENT = ROOT / "lantern-test-reel.torrent"
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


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


class RangeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path.lstrip("/") != CLIP.name:
            self.send_error(404)
            return
        size = CLIP.stat().st_size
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
        with CLIP.open("rb") as handle:
            handle.seek(start)
            self.wfile.write(handle.read(end - start + 1))


if __name__ == "__main__":
    build()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), RangeHandler)
    print(f"web seed on {PORT}", file=sys.stderr, flush=True)
    server.serve_forever()
