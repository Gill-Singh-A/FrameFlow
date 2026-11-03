from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.core.config import Settings
from app.db.session import current_revision, head_revision
from app.media.tools import tool_version
from app.schemas.system import Check, Ready
from app.torrent.engine import TorrentEngine


async def _database(engine: AsyncEngine, url: str) -> Check:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        current = await current_revision(engine)
    except SQLAlchemyError:
        return Check(name="database", status="failed", detail="The database is not reachable.")
    head = head_revision(url)
    if current != head:
        return Check(
            name="database", status="failed", detail=f"Schema {current} does not match {head}."
        )
    return Check(name="database", status="ok", detail=f"Schema {current}")


def _data_dir(settings: Settings) -> Check:
    if os.access(settings.data_dir, os.W_OK):
        return Check(name="data_directory", status="ok")
    return Check(name="data_directory", status="failed", detail="Not writable.")


async def _tool(name: str, binary: str) -> Check:
    version = await tool_version(binary)
    if version:
        return Check(name=name, status="ok", detail=version)
    return Check(name=name, status="degraded", detail="Not found. Playback features need it.")


async def _torrent_engine(engine: TorrentEngine) -> Check:
    state = await engine.diagnostics()
    if not state.running:
        return Check(name="torrent_engine", status="ok", detail=f"libtorrent {state.version}, idle")
    if not state.listening:
        return Check(
            name="torrent_engine",
            status="degraded",
            detail=f"libtorrent {state.version}, not listening for peers",
        )
    return Check(
        name="torrent_engine",
        status="ok",
        detail=f"libtorrent {state.version}, peer port {state.listen_port}",
    )


async def readiness(
    engine: AsyncEngine, settings: Settings, torrent_engine: TorrentEngine
) -> Ready:
    checks = [
        await _database(engine, settings.resolved_database_url),
        _data_dir(settings),
        await _tool("ffmpeg", settings.ffmpeg_path),
        await _tool("ffprobe", settings.ffprobe_path),
        await _torrent_engine(torrent_engine),
    ]
    statuses = {check.status for check in checks}
    overall = "failed" if "failed" in statuses else "degraded" if "degraded" in statuses else "ok"
    return Ready(status=overall, version=__version__, checks=checks)
