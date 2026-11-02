from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path
from fastapi.responses import FileResponse

from app.api.deps import ContainerDep

router = APIRouter(prefix="/artwork", tags=["artwork"])


@router.get("/{ref:path}", response_class=FileResponse)
async def artwork(
    container: ContainerDep, ref: Annotated[str, Path(max_length=512)]
) -> FileResponse:
    cached = await container.artwork.get(ref)
    return FileResponse(
        cached.path,
        media_type=cached.content_type,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )
