from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    artwork,
    auth,
    backups,
    cache,
    catalog,
    diagnostics,
    health,
    library,
    media,
    playback,
    settings,
    sources,
    torrent_search,
)

api_router = APIRouter(prefix="/api/v1")
for module in (
    health,
    auth,
    catalog,
    media,
    library,
    artwork,
    settings,
    sources,
    playback,
    cache,
    backups,
    diagnostics,
    torrent_search,
):
    api_router.include_router(module.router)
