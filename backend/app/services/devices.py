"""Pairing LAN devices with one-time codes, and recognising them afterwards.

A code is 8 characters from a 31-character alphabet without look-alikes (about 40
bits), lives ten minutes, and works once. Every wrong guess counts against all live codes, and a
code is void after MAX_FAILURES of them, on top of per-address rate limits at the
route. A paired device gets a random 256-bit token in an HttpOnly cookie; only its
SHA-256 is stored.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError, NotFoundError
from app.core.logging import get_logger
from app.db.models import PairedDevice, PairingCode

log = get_logger(__name__)

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LENGTH = 8
CODE_TTL = timedelta(minutes=10)
MAX_FAILURES = 10
MAX_DEVICES = 50
SEEN_WRITE_SECONDS = 300.0
CACHE_SECONDS = 30.0


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    id: str
    name: str


class DeviceRegistry:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        # token hash -> (identity, cached until): sign-in checks on every request.
        self._cache: dict[str, tuple[DeviceIdentity, float]] = {}
        self._seen: dict[str, float] = {}

    async def create_code(self) -> tuple[str, datetime]:
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        expires = datetime.now(UTC) + CODE_TTL
        async with self.sessions() as session:
            session.add(PairingCode(code_hash=_hash(code), expires_at=expires))
            await session.commit()
        log.info("pairing_code_created")
        return format_code(code), expires

    async def pair(self, code: str, name: str, address: str | None) -> tuple[str, DeviceIdentity]:
        """Returns (token, device). Raises a 403 for any wrong, used, or expired code."""
        now = datetime.now(UTC)
        wanted = _hash(normalize_code(code))
        async with self.sessions() as session:
            live = list(
                await session.scalars(
                    select(PairingCode).where(
                        PairingCode.used_at.is_(None),
                        PairingCode.expires_at > now,
                        PairingCode.failed_attempts < MAX_FAILURES,
                    )
                )
            )
            match = next((c for c in live if hmac.compare_digest(c.code_hash, wanted)), None)
            if match is None:
                if live:
                    await session.execute(
                        update(PairingCode)
                        .where(PairingCode.id.in_([c.id for c in live]))
                        .values(failed_attempts=PairingCode.failed_attempts + 1)
                    )
                    await session.commit()
                log.warning("pairing_failed", address=address)
                raise AppError(
                    "pairing_code_invalid",
                    "That code is wrong or has expired. Create a new one on a paired device "
                    "or the server.",
                    403,
                )
            count = len(
                list(
                    await session.scalars(
                        select(PairedDevice.id).where(PairedDevice.revoked_at.is_(None))
                    )
                )
            )
            if count >= MAX_DEVICES:
                raise AppError("too_many_devices", "Remove a paired device first.", 409)
            match.used_at = now
            token = secrets.token_urlsafe(32)
            device = PairedDevice(
                name=name.strip()[:80] or "Device",
                token_hash=_hash(token),
                last_seen_at=now,
                last_address=address,
            )
            session.add(device)
            await session.commit()
            identity = DeviceIdentity(device.id, device.name)
        log.info("device_paired", device_id=identity.id)
        return token, identity

    async def authenticate(self, token: str | None, address: str | None) -> DeviceIdentity | None:
        if not token or len(token) > 128:
            return None
        digest = _hash(token)
        cached = self._cache.get(digest)
        now = time.monotonic()
        if cached and cached[1] > now:
            identity = cached[0]
        else:
            async with self.sessions() as session:
                device = await session.scalar(
                    select(PairedDevice).where(
                        PairedDevice.token_hash == digest, PairedDevice.revoked_at.is_(None)
                    )
                )
            if device is None:
                self._cache.pop(digest, None)
                return None
            identity = DeviceIdentity(device.id, device.name)
            self._cache[digest] = (identity, now + CACHE_SECONDS)
        if now - self._seen.get(identity.id, 0.0) > SEEN_WRITE_SECONDS:
            self._seen[identity.id] = now
            async with self.sessions() as session:
                await session.execute(
                    update(PairedDevice)
                    .where(PairedDevice.id == identity.id)
                    .values(last_seen_at=datetime.now(UTC), last_address=address)
                )
                await session.commit()
        return identity

    async def list(self) -> list[PairedDevice]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(PairedDevice)
                .where(PairedDevice.revoked_at.is_(None))
                .order_by(PairedDevice.created_at)
            )
            return list(rows)

    async def revoke(self, device_id: str) -> None:
        async with self.sessions() as session:
            device = await session.get(PairedDevice, device_id)
            if device is None or device.revoked_at is not None:
                raise NotFoundError("device_not_found", "That device is not paired.")
            device.revoked_at = datetime.now(UTC)
            await session.commit()
        # Forget cached sign-ins so the revocation takes effect on the next request.
        self._cache = {k: v for k, v in self._cache.items() if v[0].id != device_id}
        log.info("device_revoked", device_id=device_id)
