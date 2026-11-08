"""The lawful catalog contract.

A catalog is added only after its terms and rights metadata have been reviewed. Every
candidate carries what the catalog declares about its rights, which FrameFlow reports
as stated. A title match or a large swarm is never treated as authorization.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class CatalogQuery:
    text: str
    limit: int = 24


@dataclass(frozen=True, slots=True)
class CatalogSourceCandidate:
    provider_id: str
    source_id: str
    title: str
    year: int | None
    description: str | None
    rights_statement: str  # exactly what the catalog declares
    rights_url: str | None


@runtime_checkable
class AuthorizedCatalogProvider(Protocol):
    provider_id: str
    display_name: str
    source_policy: str
    # Hosts allowed to serve this catalog's pieces over HTTP; see torrent/webseed.py.
    web_seed_hosts: frozenset[str]

    async def search(self, query: CatalogQuery) -> list[CatalogSourceCandidate]: ...

    async def get_source(self, source_id: str) -> CatalogSourceCandidate | None: ...

    async def fetch_torrent(self, source_id: str, max_bytes: int) -> bytes: ...
