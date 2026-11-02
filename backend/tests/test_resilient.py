from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from app.core.errors import AppError
from app.core.ratelimit import SlidingWindowLimiter
from app.providers.resilient import (
    CircuitBreaker,
    Pacer,
    ProviderError,
    ProviderNotFoundError,
    ResilientClient,
)

Handler = Callable[[httpx.Request], httpx.Response]


class Harness:
    def __init__(self, handler: Handler, breaker: CircuitBreaker | None = None) -> None:
        self.calls = 0
        self.sleeps: list[float] = []

        def counted(request: httpx.Request) -> httpx.Response:
            self.calls += 1
            return handler(request)

        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.client = ResilientClient(
            "fake",
            httpx.AsyncClient(transport=httpx.MockTransport(counted)),
            timeout_seconds=1,
            requests_per_second=1000,
            breaker=breaker,
            sleep=sleep,
        )

    async def get(self) -> object:
        return await self.client.get_json("https://fake.test/x")


async def test_retries_server_errors_then_succeeds() -> None:
    replies = iter([httpx.Response(503), httpx.Response(200, json={"ok": True})])
    harness = Harness(lambda _: next(replies))
    assert await harness.get() == {"ok": True}
    assert harness.calls == 2


async def test_retries_are_bounded() -> None:
    harness = Harness(lambda _: httpx.Response(500))
    with pytest.raises(ProviderError) as caught:
        await harness.get()
    assert caught.value.kind == "upstream"
    assert harness.calls == 3


async def test_timeout_is_reported_as_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderError) as caught:
        await Harness(handler).get()
    assert caught.value.kind == "timeout"


async def test_credential_failure_is_not_retried_and_does_not_trip_breaker() -> None:
    breaker = CircuitBreaker(threshold=1)
    harness = Harness(lambda _: httpx.Response(401), breaker)
    with pytest.raises(ProviderError) as caught:
        await harness.get()
    assert caught.value.kind == "auth"
    assert harness.calls == 1
    assert breaker.is_open is False


async def test_not_found_is_distinct_and_not_retried() -> None:
    harness = Harness(lambda _: httpx.Response(404))
    with pytest.raises(ProviderNotFoundError):
        await harness.get()
    assert harness.calls == 1


async def test_rate_limit_honours_bounded_retry_after() -> None:
    replies = iter(
        [httpx.Response(429, headers={"Retry-After": "120"}), httpx.Response(200, json=[])]
    )
    harness = Harness(lambda _: next(replies))
    await harness.get()
    assert harness.sleeps[0] == 5.0


async def test_malformed_body_is_a_provider_error() -> None:
    harness = Harness(lambda _: httpx.Response(200, content=b"<html>"))
    with pytest.raises(ProviderError) as caught:
        await harness.get()
    assert caught.value.kind == "malformed"


async def test_breaker_opens_then_short_circuits() -> None:
    harness = Harness(lambda _: httpx.Response(500), CircuitBreaker(threshold=2))
    for _ in range(2):
        with pytest.raises(ProviderError):
            await harness.get()
    calls = harness.calls
    with pytest.raises(ProviderError) as caught:
        await harness.get()
    assert caught.value.kind == "circuit_open"
    assert harness.calls == calls


def test_breaker_half_opens_after_cooldown_and_recovers() -> None:
    now = [0.0]
    breaker = CircuitBreaker(threshold=1, cooldown_seconds=10, clock=lambda: now[0])
    breaker.record_failure()
    assert breaker.is_open is True
    now[0] = 10.0
    assert breaker.is_open is False
    breaker.record_success()
    assert breaker.failures == 0


async def test_pacer_spaces_calls() -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    pacer = Pacer(2, clock=lambda: 100.0, sleep=sleep)
    for _ in range(3):
        await pacer.wait()
    assert waits == [0.5, 1.0]


def test_sliding_window_limiter() -> None:
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 10, clock=lambda: now[0])
    limiter.check()
    limiter.check()
    with pytest.raises(AppError) as caught:
        limiter.check()
    assert caught.value.status_code == 429
    assert caught.value.headers == {"Retry-After": "11"}
    now[0] = 10.0
    limiter.check()
