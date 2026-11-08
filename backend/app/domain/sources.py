"""Source trust states. None of these claims that content is legal."""

from __future__ import annotations

from enum import StrEnum

from app.core.errors import AppError


class AuthorizationState(StrEnum):
    AUTHORIZED_CATALOG = "authorized_catalog"
    USER_SUPPLIED = "user_supplied"
    UNVERIFIED = "unverified"
    DISABLED = "disabled"


class SourceKind(StrEnum):
    TORRENT_FILE = "torrent_file"
    MAGNET = "magnet"
    CATALOG_TORRENT = "catalog_torrent"


class Availability(StrEnum):
    PENDING_METADATA = "pending_metadata"  # a magnet that was not inspected yet
    INSPECTING = "inspecting"
    READY = "ready"
    METADATA_TIMEOUT = "metadata_timeout"
    REJECTED = "rejected"
    FAILED = "failed"


USER_PROVIDER_ID = "user"
STARTABLE_STATES = frozenset(
    {AuthorizationState.AUTHORIZED_CATALOG, AuthorizationState.USER_SUPPLIED}
)


def ensure_startable(state: str) -> None:
    """The gate in front of any swarm contact. Unverified sources never auto-start."""
    if state not in STARTABLE_STATES:
        raise AppError(
            "source_not_authorized",
            "This source has no usable authorization, so FrameFlow will not contact its swarm.",
            403,
        )
