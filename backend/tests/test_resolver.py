"""DNS over HTTPS for outbound provider traffic, and TMDB's API host fallback."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import httpcore
import httpx
import pytest

from app.core.config import Settings
from app.core.resolver import (
    DohResolver,
    ResolutionError,
    ResolvingBackend,
    ResolvingTransport,
    build_transport,
    parse_answer,
    usable_address,
)
from app.providers.metadata.tmdb import TmdbProvider, api_bases
from app.providers.resilient import ResilientClient


def answer(*records: tuple[int, str, int], status: int = 0) -> dict[str, Any]:
    return {
        "Status": status,
        "Answer": [{"name": "x", "type": t, "data": d, "TTL": ttl} for t, d, ttl in records],
    }


def test_parse_answer_keeps_public_addresses_of_the_asked_type() -> None:
    payload = answer(
        (5, "tmdb-image-prod.b-cdn.net.", 30),  # CNAME: skipped, the A records follow
        (1, "169.150.207.215", 120),
        (1, "10.0.0.5", 120),  # private: a poisoned answer must not reach the LAN
        (1, "127.0.0.1", 120),
        (28, "2606:4700::1", 60),
    )
    assert parse_answer(payload, 1) == (["169.150.207.215"], 120)
    assert parse_answer(payload, 28) == (["2606:4700::1"], 60)
    assert parse_answer(answer((1, "1.2.3.4", 5), status=3), 1) == ([], 0)  # NXDOMAIN
    assert parse_answer("nonsense", 1) == ([], 0)
    assert not usable_address("169.254.169.254")  # cloud metadata
    assert not usable_address("::1")
    assert not usable_address("not-an-ip")


def doh_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_resolver_caches_falls_back_and_tries_aaaa() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        host, kind = request.url.params["name"], request.url.params["type"]
        calls.append((request.url.host, kind))
        assert request.headers["accept"] == "application/dns-json"
        if request.url.host == "1.1.1.1":
            return httpx.Response(503)  # the first resolver is down
        if host == "v6.example" and kind == "1":
            return httpx.Response(200, json=answer())
        if host == "v6.example":
            return httpx.Response(200, json=answer((28, "2606:4700::6810:84e5", 300)))
        return httpx.Response(200, json=answer((1, "13.224.245.44", 30)))

    resolver = DohResolver(
        ["https://1.1.1.1/dns-query", "https://8.8.8.8/resolve"], doh_client(handler)
    )
    assert await resolver.resolve("api.themoviedb.org") == ["13.224.245.44"]
    assert await resolver.resolve("API.themoviedb.org.") == ["13.224.245.44"]  # cached
    assert calls == [("1.1.1.1", "1"), ("8.8.8.8", "1")]
    assert await resolver.resolve("v6.example") == ["2606:4700::6810:84e5"]


async def test_resolver_reports_failure() -> None:
    resolver = DohResolver(["https://1.1.1.1/dns-query"], doh_client(lambda _: httpx.Response(500)))
    with pytest.raises(ResolutionError):
        await resolver.resolve("api.themoviedb.org")
    assert resolver.last_error and "1.1.1.1" in resolver.last_error


class RecordingBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, refuse: Iterable[str] = ()) -> None:
        self.hosts: list[str] = []
        self.refuse = set(refuse)

    async def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        self.hosts.append(host)
        if host in self.refuse:
            raise httpcore.ConnectError(host)
        return object()


class FixedResolver(DohResolver):
    def __init__(self, addresses: list[str] | None) -> None:
        super().__init__([], doh_client(lambda _: httpx.Response(500)))
        self.addresses = addresses

    async def resolve(self, host: str) -> list[str]:
        if self.addresses is None:
            raise ResolutionError("down")
        return self.addresses


async def test_backend_connects_to_resolved_addresses_in_order() -> None:
    backend = ResolvingBackend(FixedResolver(["3.175.86.37", "3.175.86.50"]), "auto")
    inner = RecordingBackend(refuse={"3.175.86.37"})
    backend.inner = inner  # type: ignore[assignment]
    await backend.connect_tcp("api.themoviedb.org", 443)
    assert inner.hosts == ["3.175.86.37", "3.175.86.50"]
    # IP literals and localhost never go through DoH (test stubs, catalogs on a LAN IP).
    await backend.connect_tcp("127.0.0.1", 9911)
    await backend.connect_tcp("localhost", 9911)
    assert inner.hosts[-2:] == ["127.0.0.1", "localhost"]


async def test_auto_falls_back_to_system_dns_but_doh_mode_does_not() -> None:
    auto = ResolvingBackend(FixedResolver(None), "auto")
    auto.inner = RecordingBackend()  # type: ignore[assignment]
    await auto.connect_tcp("api.tmdb.org", 443)
    assert auto.inner.hosts == ["api.tmdb.org"]  # type: ignore[attr-defined]

    strict = ResolvingBackend(FixedResolver(None), "doh")
    strict.inner = RecordingBackend()  # type: ignore[assignment]
    with pytest.raises(httpcore.ConnectError):
        await strict.connect_tcp("api.tmdb.org", 443)


def test_transport_carries_the_backend_into_httpx() -> None:
    # Rebuilding httpx's pool relies on its internals; fail loudly if they move.
    resolver = FixedResolver(["3.175.86.37"])
    transport = build_transport("auto", None, resolver)
    assert isinstance(transport, ResolvingTransport)
    pool = transport._pool
    assert isinstance(pool, httpcore.AsyncConnectionPool)
    assert isinstance(pool._network_backend, ResolvingBackend)
    assert not isinstance(build_transport("system", None, resolver), ResolvingTransport)
    proxied = build_transport("auto", "http://proxy.lan:3128", resolver)
    assert isinstance(proxied, httpx.AsyncHTTPTransport)
    assert not isinstance(proxied, ResolvingTransport)


def test_tmdb_api_bases() -> None:
    assert api_bases("https://api.tmdb.org/3") == [
        "https://api.tmdb.org/3",
        "https://api.themoviedb.org/3",
    ]
    assert api_bases("https://api.themoviedb.org/3/")[1] == "https://api.tmdb.org/3"
    assert api_bases("http://127.0.0.1:9911/3") == ["http://127.0.0.1:9911/3"]


async def test_tmdb_switches_to_the_other_api_host_when_one_is_blocked(
    make_settings: Callable[..., Settings],
) -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.tmdb.org":
            raise httpx.ConnectError("blocked")
        return httpx.Response(200, json={"genres": [{"id": 18, "name": "Drama"}]})

    async def no_sleep(_: float) -> None:
        return None

    settings = make_settings(tmdb_api_base_url="https://api.tmdb.org/3")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = ResilientClient(
            "tmdb", client, timeout_seconds=1, requests_per_second=1000, sleep=no_sleep
        )
        provider = TmdbProvider(settings, http)
        assert provider.api_host == "api.tmdb.org"
        assert await provider._genre_map("movie") == {18: "Drama"}
        assert provider.api_host == "api.themoviedb.org"
        assert await provider._genre_map("tv") == {18: "Drama"}
    # The blocked host was tried (with retries) once, then never again.
    assert hosts[-1] == "api.themoviedb.org"
    assert hosts.count("api.tmdb.org") == 3


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"metadata_doh_urls": ["http://1.1.1.1/dns-query"]}, "https URLs"),
        ({"metadata_doh_urls": []}, "METADATA_DNS=system"),
        ({"metadata_proxy_url": "socks5://proxy:1080"}, "proxy URL"),
    ],
)
def test_network_settings_are_validated(
    make_settings: Callable[..., Settings], overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        make_settings(**overrides)
    make_settings(metadata_dns="system", metadata_doh_urls=[])
    make_settings(metadata_proxy_url="http://user:secret@proxy.lan:3128")


async def test_block_detection_prefers_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import resolver as module

    tried: list[str] = []

    async def fake_reachable(address: str, port: int = 443, limit_seconds: float = 4.0) -> bool:
        tried.append(address)
        return ":" not in address  # no IPv6 route, as in most containers

    monkeypatch.setattr(module, "reachable", fake_reachable)
    addresses = ["2600:9000::1", "2600:9000::2", "13.224.245.5"]
    assert await module._any_reachable(addresses) is True
    assert tried[0] == "13.224.245.5"
