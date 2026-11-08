"""Settings -> Diagnostics, its redacted export, and an on-demand network check."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Response

from app.api.deps import ContainerDep
from app.core.logging import redact_text
from app.services import diagnostics

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


def _providers(container: ContainerDep) -> list[dict[str, Any]]:
    found = []
    for provider in container.registry.all:
        http = getattr(provider, "_http", None)
        breaker = getattr(http, "breaker", None)
        found.append(
            {
                "id": provider.provider_id,
                "name": provider.display_name,
                "configured": provider.configured,
                "paused_after_failures": bool(breaker and breaker.is_open),
                "api_host": getattr(provider, "api_host", None),
            }
        )
    return found


async def _collect(container: ContainerDep) -> dict[str, Any]:
    return await diagnostics.collect(
        settings=container.settings,
        engine=container.engine,
        torrent=container.engine_torrent,
        playback=container.playback,
        cache=container.cache,
        providers=_providers(container),
        resolver=container.resolver,
    )


@router.get("")
async def read_diagnostics(container: ContainerDep) -> dict[str, Any]:
    return await _collect(container)


@router.get("/export", response_class=Response)
async def export_diagnostics(container: ContainerDep) -> Response:
    """The same report as a file to attach to a bug report. Already free of secrets;
    redaction runs over the text once more as a safety net."""
    report = await _collect(container)
    report["exported_at"] = datetime.now(UTC).isoformat()
    text = redact_text(json.dumps(report, indent=2, default=str))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        text,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="frameflow-diagnostics-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/network")
async def check_network(container: ContainerDep) -> list[dict[str, Any]]:
    """Contacts each provider's host once. Takes up to about ten seconds."""
    settings = container.settings
    targets = [
        ("TMDB API", f"{settings.tmdb_api_base_url.rstrip('/')}/configuration"),
        ("TMDB images", f"{settings.tmdb_image_base_url.rstrip('/')}/w92/"),
    ]
    if settings.tvmaze_enabled:
        targets.append(("TVmaze", f"{settings.tvmaze_api_base_url.rstrip('/')}/shows/1"))
    if settings.catalog_internet_archive_enabled:
        targets.append(("Internet Archive", f"{settings.internet_archive_base_url}/services/"))
    return await diagnostics.network_check(container.http, container.resolver, targets)
