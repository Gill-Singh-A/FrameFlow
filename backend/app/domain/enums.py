from __future__ import annotations

from enum import StrEnum


class MediaType(StrEnum):
    MOVIE = "movie"
    SERIES = "series"
    DOCUMENTARY = "documentary"
    UNKNOWN = "unknown"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class JobKind(StrEnum):
    ARTWORK_CACHE = "artwork_cache"
    TORRENT_INSPECT = "torrent_inspect"
    METADATA_MATCH = "metadata_match"
