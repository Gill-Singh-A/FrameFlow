from __future__ import annotations

from fastapi import APIRouter, Response

from app.api.deps import ContainerDep
from app.schemas.system import Live, Ready
from app.services.health import readiness

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> Live:
    return Live()


@router.get("/ready")
async def ready(container: ContainerDep, response: Response) -> Ready:
    report = await readiness(container.engine, container.settings, container.engine_torrent)
    if report.status == "failed":
        response.status_code = 503
    return report
