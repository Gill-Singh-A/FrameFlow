"""Structured logging with correlation IDs and secret redaction."""

from __future__ import annotations

import logging
import re
import sys
from collections import deque
from collections.abc import MutableMapping
from typing import Any

import structlog

_SENSITIVE_KEYS = re.compile(r"key|token|secret|password|authorization|magnet|tracker", re.I)
_SENSITIVE_VALUES = (
    re.compile(r"(api_key=)[^&\s]+", re.I),
    re.compile(r"(bearer\s+)[\w.~+/=-]+", re.I),
    re.compile(r"(magnet:\?)\S+", re.I),
)
REDACTED = "[redacted]"
# Recent warnings and errors for Settings -> Diagnostics, kept after redaction.
RECENT_PROBLEMS: deque[dict[str, Any]] = deque(maxlen=100)
_PROBLEM_LEVELS = frozenset({"warning", "error", "critical"})
_PROBLEM_FIELDS = ("kind", "code", "reason", "provider", "status", "session_id", "source_id")


def redact_text(value: str) -> str:
    for pattern in _SENSITIVE_VALUES:
        value = pattern.sub(rf"\g<1>{REDACTED}", value)
    return value


def _redact(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key, value in event.items():
        if _SENSITIVE_KEYS.search(key):
            event[key] = REDACTED
        elif isinstance(value, str):
            event[key] = redact_text(value)
    return event


def _remember(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    level = event.get("level")
    if level in _PROBLEM_LEVELS:
        entry: dict[str, Any] = {
            "time": event.get("timestamp"),
            "level": level,
            "event": str(event.get("event", ""))[:120],
        }
        for name in _PROBLEM_FIELDS:
            value = event.get(name)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                entry[name] = value if not isinstance(value, str) else value[:120]
        if "exception" in event:
            # The last line of a traceback names the error without the stack.
            lines = str(event["exception"]).strip().splitlines()
            entry["error"] = redact_text(lines[-1])[:200] if lines else None
        RECENT_PROBLEMS.append(entry)
    return event


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    renderer: Any = (
        structlog.processors.JSONRenderer() if json_output else structlog.dev.ConsoleRenderer()
    )
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,
        _redact,
        _remember,
        renderer,
    ]
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level)),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )
    # httpx logs full request URLs at INFO, which would include TMDB v3 api_key values.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)
