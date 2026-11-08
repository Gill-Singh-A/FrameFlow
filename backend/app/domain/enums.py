from __future__ import annotations

from enum import StrEnum


class MediaType(StrEnum):
    MOVIE = "movie"
    SERIES = "series"
    DOCUMENTARY = "documentary"
    UNKNOWN = "unknown"


class SessionStatus(StrEnum):
    STARTING = "starting"
    BUFFERING = "buffering"  # filling the startup buffer
    READY = "ready"
    REBUFFERING = "rebuffering"  # a read is waiting on pieces after playback began
    UNAVAILABLE = "unavailable"  # the startup buffer did not fill in time
    ERROR = "error"
    CLOSED = "closed"
    INTERRUPTED = "interrupted"  # FrameFlow stopped while the session was open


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
    TORRENT_SEARCH = "torrent_search"
