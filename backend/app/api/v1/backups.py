"""Backups: create, list, download, delete. Restoring needs the server stopped, so it
is a command (`frameflow restore`), not a route."""

from __future__ import annotations

import asyncio
import pathlib
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Path, status
from fastapi.responses import FileResponse

from app.api.deps import ContainerDep
from app.core.errors import AppError, NotFoundError
from app.schemas.system import BackupOut, CreateBackupRequest
from app.services import backup

router = APIRouter(prefix="/backups", tags=["backups"])

BackupName = Annotated[str, Path(pattern=backup.NAME.pattern, max_length=80)]
_creating = asyncio.Lock()


@router.get("")
async def list_backups(container: ContainerDep) -> list[BackupOut]:
    found = await asyncio.to_thread(backup.list_backups, container.settings)
    return [BackupOut(**asdict(b)) for b in found]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_backup(container: ContainerDep, body: CreateBackupRequest) -> BackupOut:
    if _creating.locked():
        raise AppError("backup_running", "A backup is already being made.", 409)
    async with _creating:
        try:
            made = await asyncio.to_thread(
                backup.create_backup, container.settings, include_artwork=body.include_artwork
            )
        except backup.BackupError as exc:
            raise AppError("backup_failed", str(exc), 500) from exc
    return BackupOut(**asdict(made))


def _path(container: ContainerDep, name: str) -> pathlib.Path:
    try:
        return backup.backup_path(container.settings, name)
    except backup.BackupError as exc:
        raise NotFoundError("backup_not_found", str(exc)) from exc


@router.get("/{name}", response_class=FileResponse)
async def download_backup(container: ContainerDep, name: BackupName) -> FileResponse:
    """The archive holds tracker credentials and watch history: keep it private."""
    return FileResponse(
        _path(container, name),
        media_type="application/gzip",
        filename=name,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_backup(container: ContainerDep, name: BackupName) -> None:
    path = _path(container, name)
    await asyncio.to_thread(path.unlink, True)
