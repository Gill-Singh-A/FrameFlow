from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api.deps import Container
from app.core.config import Settings
from app.main import build_engine, create_app
from app.torrent.engine import TorrentEngine
from tests.fake_upstream import TMDB_KEY, FakeUpstream

Harness = Callable[..., AbstractAsyncContextManager["Running"]]


class Running:
    def __init__(self, client: httpx.AsyncClient, container: Container, app: Any = None) -> None:
        self.client = client
        self.container = container
        self.app = app

    def remote(
        self, address: str = "192.168.1.20", host: str = "192.168.1.10:8096"
    ) -> httpx.AsyncClient:
        """A client that reaches the server from another machine on the LAN."""
        transport = httpx.ASGITransport(
            app=self.app, raise_app_exceptions=False, client=(address, 50123)
        )
        return httpx.AsyncClient(transport=transport, base_url=f"http://{host}")


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def build(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "app_env": "test",
            "app_data_dir": tmp_path / "data",
            "tmdb_api_key": TMDB_KEY,
            "log_level": "WARNING",
            **overrides,
        }
        return Settings(_env_file=None, **values)

    return build


@pytest.fixture
def harness(upstream: FakeUpstream, make_settings: Callable[..., Settings]) -> Harness:
    @asynccontextmanager
    async def start(
        engine_factory: Callable[[Settings], TorrentEngine] = build_engine, **overrides: Any
    ) -> AsyncIterator[Running]:
        app = create_app(make_settings(**overrides), httpx.MockTransport(upstream), engine_factory)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://localhost"
            ) as client:
                yield Running(client, app.state.container, app)

    return start


@pytest.fixture
async def running(harness: Harness) -> AsyncIterator[Running]:
    async with harness() as instance:
        yield instance
