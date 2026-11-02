from __future__ import annotations

import os
from importlib import import_module

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.core.config import Settings
from app.db.session import current_revision, head_revision
from app.media.tools import tool_version
from app.schemas.system import Check, Ready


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


def _torrent_engine() -> Check:
    try:
        version = import_module("libtorrent").__version__
    except ImportError:
        return Check(name="torrent_engine", status="degraded", detail="libtorrent failed to load.")
    return Check(name="torrent_engine", status="ok", detail=f"libtorrent {version}")


async def readiness(engine: AsyncEngine, settings: Settings) -> Ready:
    checks = [
        await _database(engine, settings.resolved_database_url),
        _data_dir(settings),
        await _tool("ffmpeg", settings.ffmpeg_path),
        await _tool("ffprobe", settings.ffprobe_path),
        _torrent_engine(),
    ]
    statuses = {check.status for check in checks}
    overall = "failed" if "failed" in statuses else "degraded" if "degraded" in statuses else "ok"
    return Ready(status=overall, version=__version__, checks=checks)
