from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

Make = Callable[..., Settings]


def test_defaults_bind_to_loopback(make_settings: Make) -> None:
    settings = make_settings()
    assert settings.app_host == "127.0.0.1"
    assert settings.enable_lan_access is False


def test_lan_access_needs_authentication(make_settings: Make) -> None:
    with pytest.raises(ValidationError, match="LOCAL_AUTH_REQUIRED=true"):
        make_settings(enable_lan_access=True, local_auth_required=False)
    lan = make_settings(enable_lan_access=True, app_host="0.0.0.0")  # noqa: S104
    assert lan.enable_lan_access and lan.local_auth_required


def test_non_loopback_bind_is_refused(make_settings: Make) -> None:
    with pytest.raises(ValidationError, match="not a loopback"):
        make_settings(app_host="0.0.0.0")  # noqa: S104


def test_container_may_bind_all_interfaces(make_settings: Make) -> None:
    host = "0.0.0.0"  # noqa: S104
    assert make_settings(app_host=host, app_in_container=True).app_host == host


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"app_port": 70000}, "app_port"),
        ({"tmdb_api_base_url": "ftp://example.com"}, "TMDB_API_BASE_URL"),
        ({"playback_startup_buffer_seconds": 100}, "STARTUP_BUFFER"),
    ],
)
def test_invalid_values_fail_clearly(
    make_settings: Make, overrides: dict[str, object], fragment: str
) -> None:
    with pytest.raises(ValidationError, match=fragment):
        make_settings(**overrides)


def test_production_requires_https_providers(make_settings: Make) -> None:
    with pytest.raises(ValidationError, match="https"):
        make_settings(app_env="production", tmdb_api_base_url="http://example.com")


def test_api_key_is_not_in_settings_repr(make_settings: Make) -> None:
    assert "test-tmdb-key-value" not in repr(make_settings())


def test_env_example_is_valid() -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    settings = Settings(_env_file=example)
    assert settings.app_host == "127.0.0.1"
    assert settings.app_port == 8096
    assert settings.tmdb_configured is False
