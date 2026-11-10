"""Application factory: wires configuration, persistence, providers, and routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from app import __version__
from app.api.deps import Container
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import DeviceGuard, HostOriginGuard, RequestContext
from app.core.ratelimit import SlidingWindowLimiter
from app.core.resolver import DohResolver, build_transport
from app.db.session import create_engine, create_session_factory, run_migrations
from app.providers.catalog.registry import build_catalog_registry
from app.providers.metadata.registry import build_registry
from app.providers.torrent_search.registry import build_torrent_search_providers
from app.services.artwork import ArtworkService
from app.services.backup import DataLock
from app.services.cache import CacheManager
from app.services.devices import DeviceRegistry
from app.services.jobs import JobRunner
from app.services.metadata import MetadataService
from app.services.playback import PlaybackManager
from app.services.sources import SourceService
from app.services.torrent_search import TorrentSearchService
from app.torrent.engine import TorrentEngine
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine

log = get_logger(__name__)

DATA_SUBDIRECTORIES = (
    "artwork",
    "torrent-state",
    "media-cache",
    "hls",
    "subtitles",
    "logs",
    "backups",
)
USER_AGENT = f"FrameFlow/{__version__} (self-hosted)"


def prepare_data_dir(settings: Settings) -> None:
    root = settings.data_dir
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in DATA_SUBDIRECTORIES:
        (root / name).mkdir(mode=0o700, exist_ok=True)


def build_engine(settings: Settings, http: httpx.AsyncClient | None = None) -> TorrentEngine:
    return LibtorrentEngine(
        EngineOptions(
            listen_host=settings.torrent_listen_host,
            listen_port=settings.torrent_listen_port,
            max_active=settings.torrent_max_active_sessions,
            max_metadata_bytes=settings.torrent_max_metadata_bytes,
            download_limit_kib=settings.torrent_download_limit_kib,
            upload_limit_kib=settings.torrent_upload_limit_kib,
            enable_dht=settings.torrent_enable_dht,
            enable_pex=settings.torrent_enable_pex,
            enable_lsd=settings.torrent_enable_lsd,
        ),
        http,
    )


def create_app(
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    engine_factory: Callable[..., TorrentEngine] = build_engine,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_output=settings.app_env == "production")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        prepare_data_dir(settings)
        data_lock = DataLock(settings.data_dir)
        if not data_lock.acquire():
            raise RuntimeError(
                f"Another FrameFlow is using {settings.data_dir}. Stop it, or set APP_DATA_DIR."
            )
        await asyncio.to_thread(run_migrations, settings.resolved_database_url)
        engine = create_engine(settings.resolved_database_url)
        sessions = create_session_factory(engine)
        resolver = (
            DohResolver(settings.metadata_doh_urls)
            if transport is None and settings.metadata_dns != "system"
            else None
        )
        proxy = settings.metadata_proxy_url
        outbound = transport or build_transport(
            settings.metadata_dns, proxy.get_secret_value() if proxy else None, resolver
        )
        async with httpx.AsyncClient(
            transport=outbound,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            registry = build_registry(settings, client)
            jobs = JobRunner(sessions)
            await jobs.mark_interrupted()
            metadata = MetadataService(
                registry,
                sessions,
                search_cache_hours=settings.metadata_search_cache_hours,
                deadline_seconds=settings.metadata_timeout_seconds * 2,
            )
            artwork = ArtworkService(settings.artwork_dir, registry, client)
            torrent_engine = (
                engine_factory(settings, client)
                if engine_factory is build_engine
                else engine_factory(settings)
            )
            catalog = build_catalog_registry(settings, client)
            sources = SourceService(
                settings, sessions, torrent_engine, jobs, metadata, catalog, artwork
            )
            await sources.recover()
            cache = CacheManager(settings, sessions, torrent_engine)
            await cache.load_limit()
            playback = PlaybackManager(settings, sessions, torrent_engine, sources, cache)
            await playback.start()
            search_providers = build_torrent_search_providers(settings, client)
            torrent_search = TorrentSearchService(search_providers, sources, sessions)
            app.state.container = Container(
                settings=settings,
                engine=engine,
                sessions=sessions,
                registry=registry,
                metadata=metadata,
                artwork=artwork,
                jobs=jobs,
                engine_torrent=torrent_engine,
                catalog=catalog,
                sources=sources,
                playback=playback,
                cache=cache,
                devices=DeviceRegistry(sessions),
                torrent_search=torrent_search,
                http=client,
                resolver=resolver,
                search_limiter=SlidingWindowLimiter(180, 60),
                import_limiter=SlidingWindowLimiter(30, 60),
            )
            log.info("startup_complete", version=__version__, env=settings.app_env)
            try:
                yield
            finally:
                await playback.shutdown()
                await jobs.shutdown()
                await torrent_engine.close()
                await engine.dispose()
                if resolver is not None:
                    await resolver.close()
                data_lock.release()

    app = FastAPI(
        title="FrameFlow",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    install_error_handlers(app)

    async def authenticate(token: str | None, address: str | None) -> object | None:
        container: Container | None = getattr(app.state, "container", None)
        return await container.devices.authenticate(token, address) if container else None

    # Outermost last: Host and Origin checks run first, then device pairing.
    app.add_middleware(DeviceGuard, authenticate=authenticate, enabled=settings.enable_lan_access)
    app.add_middleware(RequestContext)
    app.add_middleware(
        HostOriginGuard, trusted_hosts=settings.trusted_hosts, lan=settings.enable_lan_access
    )
    app.include_router(api_router)
    if settings.frontend_dist:
        _mount_frontend(app, settings.frontend_dist.resolve())
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str, _: Request) -> Response:
        if path == "api" or path.startswith("api/"):
            return JSONResponse(
                {"error": {"code": "not_found", "message": "Not found."}}, status_code=404
            )
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else None
            return FileResponse(candidate, headers={"Cache-Control": cache} if cache else None)
        if not index.is_file():
            return JSONResponse(
                {"error": {"code": "frontend_missing", "message": "The UI is not built."}},
                status_code=503,
            )
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
