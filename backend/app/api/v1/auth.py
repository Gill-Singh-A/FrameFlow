"""LAN device pairing. With LAN access off, everything here reports a trusted local
client and pairing is unavailable."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Path, Request, Response, status

from app.api.deps import ContainerDep
from app.core.errors import AppError
from app.core.middleware import DEVICE_COOKIE
from app.core.ratelimit import SlidingWindowLimiter
from app.schemas.system import AuthStatus, DeviceOut, PairingCodeOut, PairRequest
from app.services.devices import DeviceIdentity

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_MAX_AGE = 400 * 24 * 3600  # the longest browsers keep a cookie
_per_address: defaultdict[str, SlidingWindowLimiter] = defaultdict(
    lambda: SlidingWindowLimiter(5, 60)
)
_overall = SlidingWindowLimiter(30, 60)


def _state(request: Request) -> tuple[bool, DeviceIdentity | None]:
    """(local, device). Without LAN access every client is the local one."""
    local = getattr(request.state, "local", True)
    device = getattr(request.state, "device", None)
    return local, device if isinstance(device, DeviceIdentity) else None


def _require_trusted(container: ContainerDep, request: Request) -> DeviceIdentity | None:
    if not container.settings.enable_lan_access:
        raise AppError("lan_disabled", "LAN access is off, so there is nothing to pair.", 409)
    local, device = _state(request)
    if not local and device is None:
        raise AppError("pairing_required", "Pair this device with FrameFlow to continue.", 401)
    return device


@router.get("/status")
async def auth_status(container: ContainerDep, request: Request) -> AuthStatus:
    lan = container.settings.enable_lan_access
    local, device = _state(request)
    return AuthStatus(
        lan_enabled=lan,
        trusted=not lan or local or device is not None,
        local=local,
        device=_device_out(device, device, None) if device else None,
    )


def _device_out(
    device: DeviceIdentity, current: DeviceIdentity | None, row: object | None
) -> DeviceOut:
    return DeviceOut(
        id=device.id,
        name=device.name,
        created_at=getattr(row, "created_at", None) or datetime.now(UTC),
        last_seen_at=getattr(row, "last_seen_at", None),
        last_address=getattr(row, "last_address", None),
        current=current is not None and current.id == device.id,
    )


@router.post("/pair")
async def pair(
    container: ContainerDep, request: Request, response: Response, body: PairRequest
) -> AuthStatus:
    if not container.settings.enable_lan_access:
        raise AppError("lan_disabled", "LAN access is off, so there is nothing to pair.", 409)
    address = request.client.host if request.client else "unknown"
    _per_address[address].check()
    _overall.check()
    token, device = await container.devices.pair(body.code, body.name, address)
    response.set_cookie(
        DEVICE_COOKIE,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    local, _ = _state(request)
    return AuthStatus(
        lan_enabled=True, trusted=True, local=local, device=_device_out(device, device, None)
    )


@router.post("/pairing-codes", status_code=status.HTTP_201_CREATED)
async def create_pairing_code(container: ContainerDep, request: Request) -> PairingCodeOut:
    """A one-time code for another device. Shown once; valid for ten minutes."""
    _require_trusted(container, request)
    code, expires = await container.devices.create_code()
    return PairingCodeOut(code=code, expires_at=expires)


@router.get("/devices")
async def list_devices(container: ContainerDep, request: Request) -> list[DeviceOut]:
    current = _require_trusted(container, request)
    return [
        _device_out(DeviceIdentity(row.id, row.name), current, row)
        for row in await container.devices.list()
    ]


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    container: ContainerDep,
    request: Request,
    response: Response,
    device_id: Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")],
) -> None:
    current = _require_trusted(container, request)
    await container.devices.revoke(device_id)
    if current is not None and current.id == device_id:
        response.delete_cookie(DEVICE_COOKIE, path="/")
