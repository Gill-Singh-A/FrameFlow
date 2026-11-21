"""Builds the set of torrent search providers from configuration."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.providers.resilient import (
    FORBIDDEN_AUTOMATION,
    FORBIDDEN_CREDENTIALS,
    CircuitBreaker,
    ResilientClient,
)
from app.providers.torrent_search.base import TorrentSearchProvider
from app.providers.torrent_search.eztv import EztvProvider
from app.providers.torrent_search.nyaa import NyaaProvider
from app.providers.torrent_search.piratebay import PirateBayProvider
from app.providers.torrent_search.x1337 import X1337Provider
from app.providers.torrent_search.yts import YtsProvider


def _client(
    settings: Settings,
    client: httpx.AsyncClient,
    provider_id: str,
    *,
    requests_per_second: float = 2.0,
    forbidden_message: str = FORBIDDEN_CREDENTIALS,
) -> ResilientClient:
    """The shared outbound policy for one indexer: paced, bounded, and fused."""
    return ResilientClient(
        provider_id,
        client,
        timeout_seconds=settings.torrent_search_timeout_seconds,
        requests_per_second=requests_per_second,
        breaker=CircuitBreaker(threshold=3, cooldown_seconds=60.0),
        forbidden_message=forbidden_message,
    )


def build_torrent_search_providers(
    settings: Settings, client: httpx.AsyncClient
) -> list[TorrentSearchProvider]:
    providers: list[TorrentSearchProvider] = []

    if settings.torrent_search_piratebay_enabled:
        providers.append(
            PirateBayProvider(
                settings.torrent_search_piratebay_url,
                _client(settings, client, "piratebay"),
            )
        )

    if settings.torrent_search_yts_enabled:
        providers.append(
            YtsProvider(settings.torrent_search_yts_url, _client(settings, client, "yts"))
        )

    if settings.torrent_search_eztv_enabled:
        providers.append(
            EztvProvider(settings.torrent_search_eztv_url, _client(settings, client, "eztv"))
        )

    if settings.torrent_search_nyaa_enabled:
        providers.append(
            NyaaProvider(
                settings.torrent_search_nyaa_url,
                # Neither of the markup indexers takes a credential, so a refusal
                # from one is a refused client, not a rejected key.
                _client(settings, client, "nyaa", forbidden_message=FORBIDDEN_AUTOMATION),
            )
        )

    if settings.torrent_search_1337x_enabled:
        providers.append(
            X1337Provider(
                settings.torrent_search_1337x_url,
                # One search here is a burst of small page reads rather than the
                # single call a JSON API answers, so it is paced faster.
                _client(
                    settings,
                    client,
                    "1337x",
                    requests_per_second=5.0,
                    forbidden_message=FORBIDDEN_AUTOMATION,
                ),
                detail_limit=settings.torrent_search_1337x_detail_limit,
            )
        )

    return providers
