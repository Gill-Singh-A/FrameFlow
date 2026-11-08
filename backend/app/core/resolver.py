"""Name resolution for metadata providers, catalogs, and web seeds, with DNS over HTTPS.

Some ISPs (several in India among them) block TMDB by answering DNS queries for its
hostnames with their own block-page address, or with nothing. The servers themselves
stay reachable. Resolving those names over HTTPS, from resolvers addressed by IP so
the lookup needs no DNS of its own, gets the real addresses. TLS still verifies the
certificate against the real hostname, so a wrong answer cannot impersonate a
provider; it can only fail to connect.

Only FrameFlow's outbound HTTP client uses this: provider APIs, artwork, allow-listed
catalogs, and web seeds. Torrent peers and everything else keep the system resolver.
The DoH resolver learns which hostnames FrameFlow looks up (such as api.tmdb.org), and
nothing else; set METADATA_DNS=system to keep using only the system resolver.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any, Literal

import httpcore
import httpx

from app.core.logging import get_logger

log = get_logger(__name__)

DnsMode = Literal["auto", "doh", "system"]
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 3600
DOH_TIMEOUT_SECONDS = 5.0
MAX_ADDRESSES = 4
DEFAULT_DOH_URLS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")


class ResolutionError(Exception):
    pass


def _is_literal(host: str) -> bool:
    try:
        ip_address(host.strip("[]"))
    except ValueError:
        return host in {"localhost"}
    return True


def usable_address(value: str) -> bool:
    """Public unicast addresses only: a DoH answer must never point FrameFlow at a
    private network, loopback, or link-local service."""
    try:
        address = ip_address(value)
    except ValueError:
        return False
    return address.is_global and not address.is_multicast


@dataclass(slots=True)
class _Entry:
    addresses: list[str]
    expires: float


@dataclass(frozen=True, slots=True)
class LookupReport:
    """How a hostname resolves both ways, and whether the system answer accepts a
    connection. A system answer that doesn't connect while the DoH answer does is the
    usual sign of DNS-based blocking."""

    host: str
    system: list[str]
    system_reachable: bool
    doh: list[str]
    doh_reachable: bool


class DohResolver:
    """Resolves A (then AAAA) records over HTTPS, with a TTL-bounded cache."""

    def __init__(
        self,
        urls: Iterable[str] = DEFAULT_DOH_URLS,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.urls = list(urls)
        # Its own client, with the system resolver: the endpoints are IP literals.
        self._client = client or httpx.AsyncClient(timeout=DOH_TIMEOUT_SECONDS)
        self._cache: dict[str, _Entry] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.last_error: str | None = None

    async def close(self) -> None:
        await self._client.aclose()

    async def resolve(self, host: str) -> list[str]:
        host = host.lower().rstrip(".")
        cached = self._cache.get(host)
        if cached and cached.expires > time.monotonic():
            return cached.addresses
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            cached = self._cache.get(host)
            if cached and cached.expires > time.monotonic():
                return cached.addresses
            addresses, ttl = await self._query(host)
            ttl = min(max(ttl, MIN_TTL_SECONDS), MAX_TTL_SECONDS)
            self._cache[host] = _Entry(addresses, time.monotonic() + ttl)
            return addresses

    async def _query(self, host: str) -> tuple[list[str], int]:
        errors: list[str] = []
        for record_type in (1, 28):  # A, then AAAA
            for url in self.urls:
                try:
                    response = await self._client.get(
                        url,
                        params={"name": host, "type": str(record_type)},
                        headers={"Accept": "application/dns-json"},
                    )
                    response.raise_for_status()
                    addresses, ttl = parse_answer(response.json(), record_type)
                except (httpx.HTTPError, ValueError) as exc:
                    errors.append(f"{type(exc).__name__} from {httpx.URL(url).host}")
                    continue
                if addresses:
                    self.last_error = None
                    return addresses[:MAX_ADDRESSES], ttl
                break  # this resolver answered: there is no such record, try AAAA
        self.last_error = "; ".join(errors[-2:]) or f"No addresses for {host}"
        raise ResolutionError(self.last_error)


def parse_answer(payload: Any, record_type: int) -> tuple[list[str], int]:
    """Addresses and the smallest TTL from a DNS JSON reply, following no CNAMEs
    itself: resolvers include the chain's final records in the same answer."""
    if not isinstance(payload, dict) or payload.get("Status") != 0:
        return [], 0
    addresses: list[str] = []
    ttls: list[int] = []
    for answer in payload.get("Answer") or []:
        if not isinstance(answer, dict) or answer.get("type") != record_type:
            continue
        data = answer.get("data")
        if isinstance(data, str) and usable_address(data):
            addresses.append(data)
            ttl = answer.get("TTL")
            if isinstance(ttl, int):
                ttls.append(ttl)
    return addresses, min(ttls, default=MIN_TTL_SECONDS)


class ResolvingBackend(httpcore.AsyncNetworkBackend):
    """Connects to DoH-resolved addresses. TLS still uses the request's hostname, since
    httpcore passes it separately as the server name."""

    def __init__(self, resolver: DohResolver, mode: DnsMode) -> None:
        self.resolver = resolver
        self.mode = mode
        self.inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109  (httpcore's interface)
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        if _is_literal(host):
            return await self.inner.connect_tcp(host, port, timeout, local_address, socket_options)
        try:
            addresses = await self.resolver.resolve(host)
        except ResolutionError:
            if self.mode == "doh":
                raise httpcore.ConnectError(f"DNS over HTTPS failed for {host}") from None
            # auto: DoH is unreachable here, so the system resolver is all there is.
            return await self.inner.connect_tcp(host, port, timeout, local_address, socket_options)
        last: Exception | None = None
        for address in addresses:
            try:
                return await self.inner.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last = exc
        raise last or httpcore.ConnectError(f"No address worked for {host}")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109  (httpcore's interface)
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        return await self.inner.connect_unix_socket(path, timeout, socket_options)

    async def sleep(self, seconds: float) -> None:
        await self.inner.sleep(seconds)


class ResolvingTransport(httpx.AsyncHTTPTransport):
    """httpx's transport with the resolving backend in its connection pool."""

    def __init__(self, backend: ResolvingBackend) -> None:
        super().__init__()
        # httpx exposes no network-backend option, so the pool is rebuilt with httpx's
        # own defaults plus the backend. tests/test_resolver.py guards this.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=5.0,
            network_backend=backend,
        )


def build_transport(
    mode: DnsMode, proxy_url: str | None, resolver: DohResolver | None
) -> httpx.AsyncBaseTransport:
    if proxy_url:
        # The proxy resolves names itself, so local DNS blocking no longer matters.
        return httpx.AsyncHTTPTransport(proxy=proxy_url)
    if mode == "system" or resolver is None:
        return httpx.AsyncHTTPTransport()
    return ResolvingTransport(ResolvingBackend(resolver, mode))


async def system_lookup(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, 443, type=0)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos})


async def reachable(address: str, port: int = 443, limit_seconds: float = 4.0) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), limit_seconds)
    except (OSError, TimeoutError):
        return False
    writer.close()
    return True


async def _any_reachable(addresses: list[str]) -> bool:
    """IPv4 first: many hosts and most containers have no IPv6 route, and an unroutable
    IPv6 address must not look like a blocked one."""
    if not addresses:
        return False
    ordered = sorted(addresses, key=lambda a: ":" in a)[:4]
    results = await asyncio.gather(*(reachable(a) for a in ordered))
    return any(results)


async def compare(host: str, resolver: DohResolver) -> LookupReport:
    system, doh = await asyncio.gather(system_lookup(host), _safe_resolve(resolver, host))
    system_ok, doh_ok = await asyncio.gather(_any_reachable(system), _any_reachable(doh))
    return LookupReport(host, system, system_ok, doh, doh_ok)


async def _safe_resolve(resolver: DohResolver, host: str) -> list[str]:
    try:
        return await resolver.resolve(host)
    except ResolutionError:
        return []
