"""Pure ASGI middleware, so that the protections also cover WebSocket scopes."""

from __future__ import annotations

import time
import uuid
from urllib.parse import urlsplit

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger

log = get_logger(__name__)

CSP = "; ".join(
    [
        "default-src 'self'",
        "img-src 'self' data:",
        "media-src 'self' blob:",
        "font-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "script-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


def _hostname(netloc: str) -> str:
    return (urlsplit(f"//{netloc}").hostname or "").lower()


class HostOriginGuard:
    """Rejects DNS-rebinding and cross-site requests.

    A rebinding page reaches this server with an attacker-controlled Host, so the
    Host allow-list is what actually defends a loopback-bound service. A browser
    Origin on any state-changing or WebSocket request must be same-host as well.
    """

    def __init__(self, app: ASGIApp, trusted_hosts: frozenset[str]) -> None:
        self.app = app
        self.trusted_hosts = trusted_hosts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        problem = self._check(scope, headers)
        if problem is None:
            await self.app(scope, receive, send)
            return

        log.warning("request_rejected", reason=problem)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        response = JSONResponse(
            {"error": {"code": problem, "message": "This request is not allowed."}},
            status_code=403,
        )
        await response(scope, receive, send)

    def _check(self, scope: Scope, headers: Headers) -> str | None:
        host = _hostname(headers.get("host", ""))
        if host not in self.trusted_hosts:
            return "host_not_allowed"
        origin = headers.get("origin")
        mutating = scope["type"] == "websocket" or scope.get("method") not in {
            "GET",
            "HEAD",
            "OPTIONS",
        }
        if origin is not None and mutating:
            origin_host = urlsplit(origin).hostname
            if origin_host is None or origin_host.lower() not in self.trusted_hosts:
                return "origin_not_allowed"
        return None


class RequestContext:
    """Adds a correlation ID, access logging, and baseline security headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:16]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = CSP
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # Path only: query strings can hold search terms, which are viewing-adjacent.
            log.info(
                "http_request",
                method=scope.get("method"),
                path=scope.get("path"),
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
