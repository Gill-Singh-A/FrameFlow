from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.command import downgrade, upgrade
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.core.config import Settings
from app.core.logging import redact_text
from app.db.base import Base
from app.db.session import alembic_config
from app.main import create_app
from tests.conftest import Harness, Running


async def test_live(running: Running) -> None:
    response = await running.client.get("/api/v1/health/live")
    assert response.json() == {"status": "ok"}


async def test_ready_reports_real_dependencies(running: Running) -> None:
    body = (await running.client.get("/api/v1/health/ready")).json()
    checks = {c["name"]: c for c in body["checks"]}
    assert checks["database"]["status"] == "ok"
    assert checks["data_directory"]["status"] == "ok"
    assert checks["torrent_engine"]["detail"].startswith("libtorrent 2.")
    assert body["status"] in {"ok", "degraded"}


async def test_ready_degrades_when_ffmpeg_is_missing(harness: Harness) -> None:
    async with harness(ffmpeg_path="/nonexistent/ffmpeg") as instance:
        response = await instance.client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"


async def test_clean_start_creates_private_data_tree(running: Running) -> None:
    root = running.container.settings.data_dir
    assert (root / "app.db").is_file()
    assert (root / "media-cache").is_dir()
    assert root.stat().st_mode & 0o077 == 0


async def test_foreign_host_is_rejected(running: Running) -> None:
    response = await running.client.get("/api/v1/health/live", headers={"Host": "attacker.example"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "host_not_allowed"


async def test_rebinding_with_port_is_rejected(running: Running) -> None:
    response = await running.client.get("/api/v1/health/live", headers={"Host": "evil.test:8096"})
    assert response.status_code == 403


async def test_cross_origin_write_is_rejected(running: Running) -> None:
    response = await running.client.patch(
        "/api/v1/settings",
        json={"featured_enabled": False},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_not_allowed"


async def test_same_host_origin_write_is_allowed(running: Running) -> None:
    response = await running.client.patch(
        "/api/v1/settings",
        json={"featured_enabled": False},
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200


async def test_security_headers(running: Running) -> None:
    headers = (await running.client.get("/api/v1/health/live")).headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-request-id"]


async def test_validation_errors_use_the_envelope(running: Running) -> None:
    response = await running.client.get("/api/v1/catalog/search", params={"q": "x" * 201})
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert "xxxx" not in str(body)


async def test_unknown_route_uses_the_envelope(running: Running) -> None:
    response = await running.client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_openapi_is_generated(running: Running) -> None:
    paths = (await running.client.get("/api/openapi.json")).json()["paths"]
    assert "/api/v1/catalog/home" in paths


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("GET https://x/y?api_key=abc123&q=1", "abc123"),
        ("Authorization: Bearer abc.def", "abc.def"),
        ("magnet:?xt=urn:btih:abc&tr=https://tracker/passkey", "passkey"),
    ],
)
def test_redaction(raw: str, secret: str) -> None:
    assert secret not in redact_text(raw)


def test_models_and_migrations_agree(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(alembic_config(url), "head")
    engine = create_engine(url)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert diff == []


def test_migration_downgrades_cleanly(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(alembic_config(url), "head")
    downgrade(alembic_config(url), "base")
    assert set(inspect(create_engine(url)).get_table_names()) <= {"alembic_version"}


@pytest.fixture
def spa_app_settings(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "a.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    return dist


async def test_spa_serves_routes_and_assets(harness: Harness, spa_app_settings: Path) -> None:
    async with harness(frontend_dist=spa_app_settings) as instance:
        assert "app" in (await instance.client.get("/title/abc")).text
        asset = await instance.client.get("/assets/a.js")
        assert "immutable" in asset.headers["cache-control"]
        assert (await instance.client.get("/api/v1/nope")).status_code == 404


async def test_spa_cannot_escape_dist(harness: Harness, spa_app_settings: Path) -> None:
    async with harness(frontend_dist=spa_app_settings) as instance:
        for path in ("/..%2fsecret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"):
            assert "secret" not in (await instance.client.get(path)).text


def test_create_app_has_no_startup_side_effects(tmp_path: Path) -> None:
    root = tmp_path / "never"
    create_app(Settings(_env_file=None, app_data_dir=root))
    assert not root.exists()
