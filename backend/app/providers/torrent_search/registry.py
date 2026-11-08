"""Builds the set of torrent search providers from configuration."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.providers.resilient import CircuitBreaker, ResilientClient
from app.providers.torrent_search.base import TorrentSearchProvider
from app.providers.torrent_search.eztv import EztvProvider
from app.providers.torrent_search.piratebay import PirateBayProvider
from app.providers.torrent_search.yts import YtsProvider


def build_torrent_search_providers(
    settings: Settings, client: httpx.AsyncClient
) -> list[TorrentSearchProvider]:
    providers: list[TorrentSearchProvider] = []

    if settings.torrent_search_piratebay_enabled:
        providers.append(
            PirateBayProvider(
                settings.torrent_search_piratebay_url,
                ResilientClient(
                    "piratebay",
                    client,
                    timeout_seconds=settings.torrent_search_timeout_seconds,
                    requests_per_second=2.0,
                    breaker=CircuitBreaker(threshold=3, cooldown_seconds=60.0),
                ),
            )
        )

    if settings.torrent_search_yts_enabled:
        providers.append(
            YtsProvider(
                settings.torrent_search_yts_url,
                ResilientClient(
                    "yts",
                    client,
                    timeout_seconds=settings.torrent_search_timeout_seconds,
                    requests_per_second=2.0,
                    breaker=CircuitBreaker(threshold=3, cooldown_seconds=60.0),
                ),
            )
        )

    if settings.torrent_search_eztv_enabled:
        providers.append(
            EztvProvider(
                settings.torrent_search_eztv_url,
                ResilientClient(
                    "eztv",
                    client,
                    timeout_seconds=settings.torrent_search_timeout_seconds,
                    requests_per_second=2.0,
                    breaker=CircuitBreaker(threshold=3, cooldown_seconds=60.0),
                ),
            )
        )

    return providers
