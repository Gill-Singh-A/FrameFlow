from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

import httpx
from fastapi import Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.ratelimit import SlidingWindowLimiter
from app.core.resolver import DohResolver
from app.providers.catalog.registry import CatalogRegistry
from app.providers.metadata.registry import MetadataRegistry
from app.services.artwork import ArtworkService
from app.services.cache import CacheManager
from app.services.devices import DeviceRegistry
from app.services.jobs import JobRunner
from app.services.metadata import MetadataService
from app.services.playback import PlaybackManager
from app.services.sources import SourceService
from app.services.torrent_search import TorrentSearchService
from app.torrent.engine import TorrentEngine


@dataclass(slots=True)
class Container:
    settings: Settings
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    registry: MetadataRegistry
    metadata: MetadataService
    artwork: ArtworkService
    jobs: JobRunner
    engine_torrent: TorrentEngine
    catalog: CatalogRegistry
    sources: SourceService
    playback: PlaybackManager
    cache: CacheManager
    devices: DeviceRegistry
    torrent_search: TorrentSearchService
    http: httpx.AsyncClient
    resolver: DohResolver | None
    search_limiter: SlidingWindowLimiter
    import_limiter: SlidingWindowLimiter


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_session(container: ContainerDep) -> AsyncIterator[AsyncSession]:
    async with container.sessions() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
PageParam = Annotated[int, Query(ge=1, le=100_000)]
PageSizeParam = Annotated[int, Query(ge=1, le=100)]
