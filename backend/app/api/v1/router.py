from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import artwork, catalog, health, library, media, settings

api_router = APIRouter(prefix="/api/v1")
for module in (health, catalog, media, library, artwork, settings):
    api_router.include_router(module.router)
