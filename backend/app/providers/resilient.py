"""Outbound HTTP policy shared by providers.

Timeouts, bounded retries with jitter, per-provider pacing, and a circuit breaker
live here, so a failing provider costs one fast error and never a stalled request.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, TypeVar

import httpx

from app.core.logging import get_logger

log = get_logger(__name__)

MAX_RETRY_AFTER_SECONDS = 5.0

# What a 403 means depends on the provider: a keyed API is refusing a credential,
# while an indexer with no credentials at all is refusing an automated client.
FORBIDDEN_CREDENTIALS = "The provider rejected the configured credentials."
FORBIDDEN_AUTOMATION = "The provider refused the request; it may be blocking automated clients."

# A scraped page is parsed, not merely stored, so the parser needs a ceiling.
MAX_MARKUP_CHARACTERS = 4_000_000

T = TypeVar("T")


class ProviderError(Exception):
    """A provider failure. `kind` is stable; the text is safe to show users."""

    def __init__(self, provider_id: str, kind: str, message: str) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.kind = kind
        self.message = message


class ProviderNotFoundError(ProviderError):
    def __init__(self, provider_id: str) -> None:
        super().__init__(provider_id, "not_found", "The provider has no such title.")


class CircuitBreaker:
    def __init__(
        self,
        threshold: int = 5,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = threshold
        self.cooldown = cooldown_seconds
        self.clock = clock
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        # Past the cooldown the breaker is half-open: the next call is a trial.
        return self.clock() - self.opened_at < self.cooldown

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.clock()


class Pacer:
    """Spaces calls at a minimum interval, serving a provider's rate limit."""

    def __init__(
        self,
        requests_per_second: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.interval = 1.0 / requests_per_second
        self.clock = clock
        self.sleep = sleep
        self._next_slot = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self.clock()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        if slot > now:
            await self.sleep(slot - now)


class ResilientClient:
    def __init__(
        self,
        provider_id: str,
        client: httpx.AsyncClient,
        *,
        timeout_seconds: float,
        requests_per_second: float,
        max_retries: int = 2,
        breaker: CircuitBreaker | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        forbidden_message: str = FORBIDDEN_CREDENTIALS,
    ) -> None:
        self.provider_id = provider_id
        self.client = client
        self.timeout = timeout_seconds
        self.max_retries = max_retries
        self.breaker = breaker or CircuitBreaker()
        self.pacer = Pacer(requests_per_second, sleep=sleep)
        self.sleep = sleep
        self.forbidden_message = forbidden_message

    def _fail(self, kind: str, message: str) -> ProviderError:
        return ProviderError(self.provider_id, kind, message)

    async def get_json(
        self,
        url: str,
        *,
        params: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """The body decoded as JSON. An undecodable body counts as a provider failure."""
        return await self._get(url, params=params, headers=headers, parse=_decode_json)

    async def get_text(
        self,
        url: str,
        *,
        params: Any = None,
        headers: Mapping[str, str] | None = None,
        max_characters: int = MAX_MARKUP_CHARACTERS,
    ) -> str:
        """The body as text, cut to `max_characters` before anything parses it.

        The cap bounds parsing work, not the transfer, which the timeout bounds.
        Cutting can only truncate a trailing record, and the readers in
        `torrent_search.scrape` drop an unfinished record rather than fail the page.
        """

        def parse(response: httpx.Response) -> str:
            return response.text[:max_characters]

        return await self._get(url, params=params, headers=headers, parse=parse)

    async def _get(
        self,
        url: str,
        *,
        params: Any,
        headers: Mapping[str, str] | None,
        parse: Callable[[httpx.Response], T],
    ) -> T:
        if self.breaker.is_open:
            raise self._fail("circuit_open", "The provider is temporarily paused after failures.")

        last_error = self._fail("unavailable", "The provider could not be reached.")
        for attempt in range(self.max_retries + 1):
            if attempt:
                await self.sleep(self._backoff(attempt, last_error))
            await self.pacer.wait()
            try:
                response = await self.client.get(
                    url, params=params, headers=headers, timeout=self.timeout
                )
            except httpx.TimeoutException:
                last_error = self._fail("timeout", "The provider took too long to respond.")
                continue
            except httpx.TransportError:
                last_error = self._fail("unavailable", "The provider could not be reached.")
                continue

            if response.is_redirect:
                # The outbound client does not follow redirects by design, so a
                # redirect is not a reply: the configured address has moved, and
                # reading its empty body would look like "nothing found".
                raise self._fail(
                    "redirect", "The provider's configured address redirects elsewhere."
                )
            if response.status_code == 404:
                self.breaker.record_success()
                raise ProviderNotFoundError(self.provider_id)
            if response.status_code in {401, 403}:
                # Retrying cannot help, and it is not an outage.
                raise self._fail("auth", self.forbidden_message)
            if response.status_code == 429:
                last_error = _RateLimitedError(
                    self.provider_id, _retry_after(response.headers.get("Retry-After"))
                )
                continue
            if response.status_code >= 500:
                last_error = self._fail("upstream", "The provider returned a server error.")
                continue
            if response.status_code >= 400:
                raise self._fail("bad_request", "The provider refused the request.")

            try:
                value = parse(response)
            except ValueError:
                last_error = self._fail("malformed", "The provider returned an unreadable reply.")
                continue
            self.breaker.record_success()
            return value

        self.breaker.record_failure()
        log.warning("provider_failed", provider=self.provider_id, kind=last_error.kind)
        raise last_error

    @staticmethod
    def _backoff(attempt: int, error: ProviderError) -> float:
        if isinstance(error, _RateLimitedError):
            return error.retry_after
        # Full jitter: non-cryptographic by design.
        return random.uniform(0, 0.25 * 2**attempt)  # noqa: S311


def _decode_json(response: httpx.Response) -> Any:
    return response.json()


class _RateLimitedError(ProviderError):
    def __init__(self, provider_id: str, retry_after: float) -> None:
        super().__init__(provider_id, "rate_limited", "The provider is rate limiting requests.")
        self.retry_after = retry_after


def _retry_after(value: str | None) -> float:
    try:
        return min(max(float(value or 1), 0.0), MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        return 1.0
