"""Runs FFmpeg for one playback session's HLS conversion.

FFmpeg starts at the segment the player asks for and works forward. A request far
from what it is producing (a seek) restarts it at that segment. When it gets more
than the configured lead ahead of the player it is paused with SIGSTOP, so it does
not convert, or pull from the swarm, a whole film nobody is watching yet; it is
resumed when the player catches up.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.logging import get_logger
from app.media.hls import Profile, ffmpeg_arguments, segment_name, subtitle_file

log = get_logger(__name__)

TranscodeState = Literal["idle", "running", "paused", "finished", "failed"]
POLL_SECONDS = 0.2
THROTTLE_SECONDS = 1.0
CACHE_CHECK_SECONDS = 10.0
STDERR_TAIL_BYTES = 2048
LOOKAHEAD_SEGMENTS = 3  # a request this close to the encoder waits instead of restarting


class TranscodeError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TranscodeStatus:
    state: TranscodeState
    run_start: int | None
    produced: int  # segments ready from the run start, contiguous
    error: str | None


class Transcoder:
    def __init__(
        self,
        *,
        ffmpeg: str,
        input_url: str,
        directory: Path,
        profile: Profile,
        generation: int,
        segment_seconds: int,
        segment_count: int,
        audio_stream: int | None,
        subtitle_streams: list[int],
        preset: str,
        threads: int,
        nice: int,
        ahead_segments: int,
        max_cache_bytes: int,
        segment_timeout: float,
    ) -> None:
        self.ffmpeg = ffmpeg
        self.input_url = input_url
        self.directory = directory
        self.profile = profile
        self.generation = generation
        self.segment_seconds = segment_seconds
        self.segment_count = segment_count
        self.audio_stream = audio_stream
        self.subtitle_streams = subtitle_streams
        self.preset = preset
        self.threads = threads
        self.nice = nice
        self.ahead_segments = ahead_segments
        self.max_cache_bytes = max_cache_bytes
        self.segment_timeout = segment_timeout
        self.process: asyncio.subprocess.Process | None = None
        self.run_start: int | None = None
        self.last_requested = 0
        self.paused = False
        self.error: str | None = None
        self._stderr = bytearray()
        self._stderr_task: asyncio.Task[None] | None = None
        self._throttle: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._stopped = False
        self._last_cache_check = 0.0
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    # --- state --------------------------------------------------------------

    def path(self, index: int) -> Path:
        return self.directory / segment_name(self.generation, index)

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def produced(self) -> int:
        """Segments on disk from the current run's start, without a gap."""
        if self.run_start is None:
            return 0
        index = self.run_start
        while index < self.segment_count and self.path(index).exists():
            index += 1
        return index - self.run_start

    def status(self) -> TranscodeStatus:
        if self.error:
            state: TranscodeState = "failed"
        elif self.running:
            state = "paused" if self.paused else "running"
        elif self.process is not None:
            state = "finished"
        else:
            state = "idle"
        return TranscodeStatus(state, self.run_start, self.produced(), self.error)

    # --- requests -------------------------------------------------------------

    async def segment(self, index: int) -> Path:
        """Returns the segment's file once it exists, starting FFmpeg if needed."""
        if not 0 <= index < self.segment_count:
            raise TranscodeError("That segment does not exist.")
        self.last_requested = index
        path = self.path(index)
        if path.exists():
            await self._unthrottle_if_needed()
            return path
        async with self._lock:
            if not self._covers(index):
                await self._start(index)
            await self._unthrottle_if_needed()
        deadline = time.monotonic() + self.segment_timeout
        while not path.exists():
            if self._stopped:
                raise TranscodeError("Conversion stopped.")
            process = self.process
            if process is not None and process.returncode is not None and not path.exists():
                if process.returncode != 0:
                    raise TranscodeError(self.error or "Conversion failed.")
                if self.run_start is not None and self.run_start <= index:
                    # FFmpeg reached the end without it: the file is shorter than probed.
                    raise TranscodeError("The video ends before this point.")
                async with self._lock:
                    if not self._covers(index):
                        await self._start(index)
            if time.monotonic() > deadline:
                raise TimeoutError
            await asyncio.sleep(POLL_SECONDS)
        return path

    def _covers(self, index: int) -> bool:
        if not self.running or self.run_start is None:
            return False
        frontier = self.run_start + self.produced()
        return self.run_start <= index <= frontier + LOOKAHEAD_SEGMENTS

    async def _unthrottle_if_needed(self) -> None:
        if self.paused and self.produced_ahead() <= self.ahead_segments // 2:
            self._signal(signal.SIGCONT)
            self.paused = False

    def produced_ahead(self) -> int:
        if self.run_start is None:
            return 0
        return self.run_start + self.produced() - self.last_requested

    # --- process control ------------------------------------------------------

    async def _start(self, index: int) -> None:
        await self._kill()
        self.error = None
        self.run_start = index
        arguments = ffmpeg_arguments(
            ffmpeg=self.ffmpeg,
            input_url=self.input_url,
            directory=self.directory,
            profile=self.profile,
            generation=self.generation,
            start_index=index,
            segment_seconds=self.segment_seconds,
            audio_stream=self.audio_stream,
            subtitle_streams=self.subtitle_streams,
            preset=self.preset,
            threads=self.threads,
        )
        nice = shutil.which("nice") if self.nice else None
        if nice:
            # Playback and the API come first, unless TRANSCODE_NICE says otherwise.
            arguments = [nice, "-n", str(self.nice), *arguments]
        try:
            self.process = await asyncio.create_subprocess_exec(
                *arguments,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            self.error = "FFmpeg is not available."
            raise TranscodeError(self.error) from exc
        self._stderr = bytearray()
        self._stderr_task = asyncio.create_task(self._collect_stderr(self.process))
        if self._throttle is None:
            self._throttle = asyncio.create_task(self._throttle_loop())
        log.info("transcode_started", segment=index, profile=self.profile.id)

    async def _collect_stderr(self, process: asyncio.subprocess.Process) -> None:
        assert process.stderr is not None
        while chunk := await process.stderr.read(4096):
            self._stderr = (self._stderr + chunk)[-STDERR_TAIL_BYTES:]
        code = await process.wait()
        if code not in (0, -signal.SIGKILL, -signal.SIGTERM) and process is self.process:
            self.error = self._summary()
            log.info("transcode_failed", code=code)

    def _summary(self) -> str:
        """The last FFmpeg message, without the gateway URL, for diagnostics."""
        text = self._stderr.decode("utf-8", "replace").replace(self.input_url, "<input>")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        detail = lines[-1][:200] if lines else "no details"
        return f"Conversion failed: {detail}"

    def _signal(self, sig: signal.Signals) -> None:
        if self.running and self.process is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, sig)

    async def _kill(self) -> None:
        process = self.process
        if process is None or process.returncode is not None:
            return
        self.process = None  # its exit is expected, not an error
        self._signal_process(process, signal.SIGCONT)
        self._signal_process(process, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), 5)
        self.paused = False
        # A killed run can leave a partial temporary segment behind.
        for leftover in self.directory.glob("*.tmp"):
            leftover.unlink(missing_ok=True)

    @staticmethod
    def _signal_process(process: asyncio.subprocess.Process, sig: signal.Signals) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, sig)

    async def _throttle_loop(self) -> None:
        while not self._stopped:
            await asyncio.sleep(THROTTLE_SECONDS)
            try:
                if self.running:
                    ahead = self.produced_ahead()
                    if not self.paused and ahead > self.ahead_segments:
                        self._signal(signal.SIGSTOP)
                        self.paused = True
                    elif self.paused and ahead <= self.ahead_segments // 2:
                        self._signal(signal.SIGCONT)
                        self.paused = False
                if time.monotonic() - self._last_cache_check > CACHE_CHECK_SECONDS:
                    self._last_cache_check = time.monotonic()
                    await asyncio.to_thread(self._trim_cache)
            except Exception:
                log.exception("transcode_throttle_failed")

    def _trim_cache(self) -> None:
        """Deletes the segments farthest from the playhead once over the cache limit."""
        segments = [p for p in self.directory.glob("g*-*.ts") if p.is_file()]
        sizes = {p: p.stat().st_size for p in segments}
        total = sum(sizes.values())
        if total <= self.max_cache_bytes:
            return

        def distance(path: Path) -> int:
            try:
                index = int(path.stem.rsplit("-", 1)[1])
            except (IndexError, ValueError):
                return 1 << 30
            # Old generations and segments behind the player go first.
            stale = not path.name.startswith(f"g{self.generation}-")
            behind = index < self.last_requested
            return (1 << 29) * stale + abs(index - self.last_requested) * (2 if behind else 1)

        for path in sorted(segments, key=distance, reverse=True):
            if total <= self.max_cache_bytes * 0.8:
                break
            if path.name.startswith(f"g{self.generation}-") and (
                abs(int(path.stem.rsplit("-", 1)[1]) - self.last_requested) <= 2
            ):
                continue
            path.unlink(missing_ok=True)
            total -= sizes[path]

    def subtitle_texts(self, stream: int) -> list[str]:
        files = sorted(self.directory.glob(f"sub-{stream}-r*.vtt"))
        texts = []
        for file in files:
            with contextlib.suppress(OSError):
                texts.append(file.read_text("utf-8", "replace"))
        return texts

    def subtitle_path(self, stream: int, start_index: int) -> Path:
        return subtitle_file(self.directory, stream, start_index)

    async def stop(self) -> None:
        self._stopped = True
        if self._throttle:
            self._throttle.cancel()
        await self._kill()
        if self._stderr_task:
            self._stderr_task.cancel()
