"""Small sliding-window limiter for import and search endpoints."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from app.core.errors import AppError


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._hits: deque[float] = deque()

    def check(self) -> None:
        now = self.clock()
        while self._hits and now - self._hits[0] >= self.window:
            self._hits.popleft()
        if len(self._hits) >= self.limit:
            retry_after = max(1, int(self.window - (now - self._hits[0])) + 1)
            raise AppError(
                "rate_limited",
                "Too many requests. Please wait a moment.",
                429,
                {"Retry-After": str(retry_after)},
            )
        self._hits.append(now)
