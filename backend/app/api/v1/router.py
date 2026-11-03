from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import artwork, catalog, health, library, media, playback, settings, sources

api_router = APIRouter(prefix="/api/v1")
for module in (health, catalog, media, library, artwork, settings, sources, playback):
    api_router.include_router(module.router)
