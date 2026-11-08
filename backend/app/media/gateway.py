"""A loopback HTTP server that lets FFmpeg read a torrent-backed file with seeks.

FFmpeg cannot use FrameFlow's reader directly, and a pipe cannot seek, which most
containers need (an MKV's cues, an MP4's index, an AVI's idx1). This server listens
on 127.0.0.1 at a random port and answers range requests for registered files only,
each under an unguessable path. Reads go through the same piece-aware reader as
browser playback, so FFmpeg waits for pieces instead of reading holes in the cache.

It speaks just enough HTTP/1.1 for FFmpeg: GET and HEAD, one optional byte range,
and one response per connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.core.logging import get_logger
from app.media.ranges import UnsatisfiableRange, parse_range
from app.torrent.engine import ReadTimeoutError, TorrentEngineError

log = get_logger(__name__)

CHUNK_BYTES = 256 * 1024
MAX_HEADER_BYTES = 8 * 1024
HEADER_TIMEOUT_SECONDS = 10.0
READ_TIMEOUT_SECONDS = 30.0


@dataclass(slots=True)
class GatewayTarget:
    size: int
    content_type: str
    read: Callable[[int, int, float], Awaitable[bytes]]
    on_read: Callable[[int], Awaitable[None]]
    alive: Callable[[], bool]


class MediaGateway:
    def __init__(self) -> None:
        self._targets: dict[str, GatewayTarget] = {}
        self._server: asyncio.Server | None = None
        self._port = 0
        self._connections: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self._port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is None:
            return
        self._server.close()
        for task in list(self._connections):
            task.cancel()
        with contextlib.suppress(Exception):
            await self._server.wait_closed()
        self._server = None

    def register(self, target: GatewayTarget) -> tuple[str, str]:
        """Returns (key, url). The key is the only way to reach the file."""
        if self._server is None:
            raise RuntimeError("the media gateway is not running")
        key = secrets.token_urlsafe(24)
        self._targets[key] = target
        return key, f"http://127.0.0.1:{self._port}/{key}"

    def unregister(self, key: str) -> None:
        self._targets.pop(key, None)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._connections.add(task)
        try:
            await self._serve(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass  # FFmpeg closes connections whenever it seeks
        except RuntimeError:
            # uvloop reports a write to a transport the peer closed this way.
            if not writer.is_closing():
                log.exception("gateway_request_failed")
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("gateway_request_failed")
        finally:
            if task is not None:
                self._connections.discard(task)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEADER_TIMEOUT_SECONDS)
        except asyncio.LimitOverrunError:
            await _reply(writer, 431)
            return
        if len(head) > MAX_HEADER_BYTES:
            await _reply(writer, 431)
            return
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            await _reply(writer, 400)
            return
        method, path = parts[0], parts[1]
        if method not in {"GET", "HEAD"}:
            await _reply(writer, 405)
            return
        target = self._targets.get(path.lstrip("/").split("?", 1)[0])
        if target is None or not target.alive():
            await _reply(writer, 404)
            return
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().casefold()] = value.strip()

        size = target.size
        try:
            requested = parse_range(headers.get("range"), size)
        except UnsatisfiableRange:
            await _reply(writer, 416, {"Content-Range": f"bytes */{size}"})
            return
        start, end = (requested.start, requested.end) if requested else (0, size - 1)
        response = {
            "Content-Type": target.content_type,
            "Content-Length": str(end - start + 1),
            "Accept-Ranges": "bytes",
        }
        if requested:
            response["Content-Range"] = f"bytes {start}-{end}/{size}"
        await _reply(writer, 206 if requested else 200, response)
        if method == "HEAD":
            return

        await target.on_read(start)
        position = start
        while position <= end and target.alive():
            length = min(CHUNK_BYTES, end - position + 1)
            try:
                chunk = await target.read(position, length, READ_TIMEOUT_SECONDS)
            except ReadTimeoutError:
                # A slow swarm is not the end of the file: keep waiting while the
                # session lives, or FFmpeg would take the short body as EOF.
                continue
            except TorrentEngineError:
                return
            if not chunk or writer.is_closing():
                return  # FFmpeg hung up, as it does whenever it seeks
            writer.write(chunk)
            await writer.drain()  # backpressure: FFmpeg reads only as fast as it encodes
            position += len(chunk)
            await target.on_read(position)


_REASONS = {
    200: "OK",
    206: "Partial Content",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    416: "Range Not Satisfiable",
    431: "Request Header Fields Too Large",
}


async def _reply(
    writer: asyncio.StreamWriter, status: int, headers: dict[str, str] | None = None
) -> None:
    lines = [f"HTTP/1.1 {status} {_REASONS[status]}", "Connection: close"]
    lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
    if status >= 400:
        lines.append("Content-Length: 0")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    await writer.drain()
