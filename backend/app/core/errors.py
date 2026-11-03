"""Stable error codes and the single error envelope the API returns."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

log = get_logger(__name__)


class AppError(Exception):
    """An expected failure with a stable code and a message safe to show users."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.headers = headers


class NotFoundError(AppError):
    def __init__(self, code: str = "not_found", message: str = "Not found.") -> None:
        super().__init__(code, message, status.HTTP_404_NOT_FOUND)


def _envelope(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **extra}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            _envelope(exc.code, exc.message), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Echo locations and messages only; `input` could hold rejected user data.
        fields = [
            {"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()
        ]
        return JSONResponse(
            _envelope("validation_error", "The request is not valid.", fields=fields),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        return JSONResponse(
            _envelope(code, str(exc.detail)), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, RuntimeError) and "shorter than Content-Length" in str(exc):
            # A media stream ended early on purpose (the session stopped, or a piece
            # timed out). The client sees a short body and requests the rest again.
            log.info("stream_truncated")
        else:
            log.error("unhandled_error", error_type=type(exc).__name__, exc_info=exc)
        return JSONResponse(
            _envelope("internal_error", "Something went wrong on the server."),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
