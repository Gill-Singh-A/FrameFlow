"""Settings -> Diagnostics: what is running, how healthy it is, and recent problems.

Everything here is safe to show and to export: no keys, tokens, tracker URLs, file
paths, titles, or viewing history. Credentials appear only as configured or not.
"""

from __future__ import annotations

import asyncio
import os
import resource
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.core.config import Settings
from app.core.logging import RECENT_PROBLEMS
from app.core.resolver import DohResolver, compare
from app.db.session import BACKEND_ROOT, current_revision, head_revision
from app.media.tools import tool_version
from app.services.cache import CacheManager
from app.services.playback import PlaybackManager
from app.torrent.engine import TorrentEngine

STARTED = time.monotonic()


def build_commit() -> str:
    commit = os.environ.get("FRAMEFLOW_BUILD_COMMIT", "").strip()
    if commit:
        return commit[:40]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],  # noqa: S607  (git from PATH)
            cwd=BACKEND_ROOT,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


BUILD_COMMIT = build_commit()


def process_resources() -> dict[str, Any]:
    usage = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    rss = None
    status = Path("/proc/self/status")
    if status.is_file():
        for line in status.read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
    fds = Path("/proc/self/fd")
    return {
        "uptime_seconds": round(time.monotonic() - STARTED),
        "memory_bytes": rss if rss is not None else usage.ru_maxrss * 1024,
        "cpu_seconds": round(usage.ru_utime + usage.ru_stime, 1),
        # FFmpeg and ffprobe runs that have finished.
        "child_cpu_seconds": round(children.ru_utime + children.ru_stime, 1),
        "open_files": len(os.listdir(fds)) if fds.is_dir() else None,
        "threads": len(os.listdir("/proc/self/task")) if Path("/proc/self/task").is_dir() else None,
    }


async def database(engine: AsyncEngine, settings: Settings) -> dict[str, Any]:
    try:
        current = await current_revision(engine)
    except Exception:  # noqa: BLE001  (reported, not raised)
        return {
            "ok": False,
            "schema": None,
            "latest": head_revision(settings.resolved_database_url),
        }
    latest = head_revision(settings.resolved_database_url)
    return {"ok": current == latest, "schema": current, "latest": latest}


async def collect(
    *,
    settings: Settings,
    engine: AsyncEngine,
    torrent: TorrentEngine,
    playback: PlaybackManager,
    cache: CacheManager,
    providers: list[dict[str, Any]],
    resolver: DohResolver | None,
) -> dict[str, Any]:
    ffmpeg, ffprobe, state, report, db = await asyncio.gather(
        tool_version(settings.ffmpeg_path),
        tool_version(settings.ffprobe_path),
        torrent.diagnostics(),
        cache.report(),
        database(engine, settings),
    )
    sessions = []
    for live in playback.live.values():
        status = live.transcoder.status() if live.transcoder else None
        sessions.append(
            {
                "id": live.id[:8],
                "status": str(live.status),
                "delivery": live.delivery,
                "profile": live.profile.id if live.profile else None,
                "converting": status.state if status else None,
                "buffered_seconds": round(live.buffered_bytes / live.byte_rate, 1),
                "download_rate": live.network.download_rate,
                "peers": live.network.peers,
            }
        )
    return {
        "app": {
            "version": __version__,
            "commit": BUILD_COMMIT,
            "environment": settings.app_env,
            "lan_access": settings.enable_lan_access,
        },
        "database": db,
        "tools": {"ffmpeg": ffmpeg, "ffprobe": ffprobe},
        "torrent_engine": {
            "version": state.version,
            "running": state.running,
            "listening": state.listening,
            "listen_port": state.listen_port,
            "active_torrents": state.active_torrents,
            "max_sessions": settings.torrent_max_active_sessions,
        },
        "metadata_network": {
            "dns": settings.metadata_dns,
            "proxy": settings.metadata_proxy_url is not None,
            "doh_error": resolver.last_error if resolver else None,
        },
        "providers": providers,
        "cache": {
            "media_bytes": report.media_bytes,
            "limit_bytes": report.limit_bytes,
            "conversion_bytes": report.conversion_bytes,
            "artwork_bytes": report.artwork_bytes,
            "backup_bytes": report.backup_bytes,
            "cached_sources": len(report.sources),
            "evicted_bytes_since_start": cache.evicted_total,
        },
        "sessions": sessions,
        "conversion": {
            "enabled": settings.transcode_enabled,
            "max_sessions": settings.transcode_max_sessions,
            "running": sum(1 for s in sessions if s["converting"] in {"running", "paused"}),
        },
        "process": process_resources(),
        "recent_problems": list(RECENT_PROBLEMS)[-30:][::-1],
    }


async def network_check(
    client: httpx.AsyncClient,
    resolver: DohResolver | None,
    targets: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Tries each provider URL through FrameFlow's own client, and explains DNS blocking
    when the system resolver's answer doesn't connect but the DoH answer does."""

    async def one(name: str, url: str) -> dict[str, Any]:
        host = httpx.URL(url).host
        started = time.monotonic()
        try:
            response = await client.get(url, timeout=10)
            reached, detail = True, f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            reached, detail = False, type(exc).__name__
        elapsed = round((time.monotonic() - started) * 1000)
        verdict = "reachable" if reached else "unreachable"
        lookup = await compare(host, resolver) if resolver else None
        if lookup and not lookup.system_reachable and lookup.doh_reachable:
            verdict = "dns_blocked_bypassed" if reached else "dns_blocked"
        return {
            "name": name,
            "host": host,
            "reached": reached,
            "detail": detail,
            "milliseconds": elapsed,
            "verdict": verdict,
            "system_dns_works": lookup.system_reachable if lookup else None,
            "doh_works": lookup.doh_reachable if lookup else None,
        }

    return list(await asyncio.gather(*(one(name, url) for name, url in targets)))
