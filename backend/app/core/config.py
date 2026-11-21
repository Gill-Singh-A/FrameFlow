"""Deployment configuration, validated once at startup."""

from __future__ import annotations

from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    # The repository-root file is shared with Docker Compose; backend/.env overrides it.
    model_config = SettingsConfigDict(
        env_file=(_BACKEND_ROOT.parent / ".env", _BACKEND_ROOT / ".env"),
        extra="ignore",
        populate_by_name=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "0.0.0.0"  # noqa: S104
    app_port: int = Field(default=8096, ge=1, le=65535)
    app_data_dir: Path = Path("./data")
    database_url: str | None = None
    frontend_dist: Path | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Metadata. The API host is configurable because some ISPs block one TMDB
    # hostname while the other stays reachable; see docs/troubleshooting.md.
    tmdb_api_key: SecretStr | None = None
    tmdb_api_base_url: str = "https://api.tmdb.org/3"
    tmdb_image_base_url: str = "https://image.tmdb.org/t/p"
    tvmaze_enabled: bool = True
    tvmaze_api_base_url: str = "https://api.tvmaze.com"
    tvmaze_image_base_url: str = "https://static.tvmaze.com"
    metadata_timeout_seconds: float = Field(default=6.0, gt=0, le=30)
    # How provider, artwork, catalog, and web-seed hostnames are resolved. "auto" uses
    # DNS over HTTPS and falls back to the system resolver if DoH is unreachable;
    # "doh" never falls back; "system" never uses DoH. See docs/troubleshooting.md.
    metadata_dns: Literal["auto", "doh", "system"] = "auto"
    metadata_doh_urls: list[str] = Field(
        default_factory=lambda: ["https://1.1.1.1/dns-query", "https://8.8.8.8/resolve"]
    )
    # Optional HTTP(S) proxy for the same traffic, for networks that block more than DNS.
    metadata_proxy_url: SecretStr | None = None
    metadata_search_cache_hours: int = Field(default=24, ge=0, le=720)

    # Torrent engine
    torrent_listen_port: int = Field(default=51413, ge=1024, le=65535)
    torrent_max_active_sessions: int = Field(default=2, ge=1, le=16)
    torrent_download_limit_kib: int = Field(default=0, ge=0)
    torrent_upload_limit_kib: int = Field(default=0, ge=0)
    torrent_enable_dht: bool = True
    torrent_enable_pex: bool = True
    torrent_enable_lsd: bool = False
    torrent_listen_host: str = "0.0.0.0"  # noqa: S104  (the peer port, not the web UI)
    torrent_metadata_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    torrent_max_metadata_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    torrent_max_files: int = Field(default=10_000, ge=1, le=100_000)
    torrent_max_total_gib: int = Field(default=500, ge=1)
    torrent_max_path_length: int = Field(default=1024, ge=64, le=4096)

    # Lawful catalogs. Each is off until the administrator enables it.
    catalog_internet_archive_enabled: bool = False
    internet_archive_base_url: str = "https://archive.org"

    # Torrent search indexers (personal use)
    torrent_search_piratebay_enabled: bool = False
    torrent_search_piratebay_url: str = "https://apibay.org"
    torrent_search_yts_enabled: bool = False
    torrent_search_yts_url: str = "https://yts.mx"
    torrent_search_eztv_enabled: bool = False
    torrent_search_eztv_url: str = "https://eztv.re"
    torrent_search_nyaa_enabled: bool = False
    torrent_search_nyaa_url: str = "https://nyaa.si"
    torrent_search_1337x_enabled: bool = False
    torrent_search_1337x_url: str = "https://1337x.to"
    # 1337x puts an info hash only on a result's own page, so each result followed
    # costs another request. This caps how many of the best-seeded rows are followed.
    torrent_search_1337x_detail_limit: int = Field(default=10, ge=1, le=30)
    torrent_search_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    torrent_search_auto_source: bool = True

    # Playback
    playback_startup_buffer_seconds: int = Field(default=20, ge=1, le=300)
    playback_forward_buffer_seconds: int = Field(default=90, ge=5, le=1800)
    playback_backward_buffer_seconds: int = Field(default=15, ge=0, le=600)
    # Downloaded media kept for titles not playing right now; the oldest go first.
    playback_max_cache_gib: float = Field(default=30, gt=0)
    playback_startup_timeout_seconds: float = Field(default=120.0, gt=0, le=1800)
    playback_read_timeout_seconds: float = Field(default=45.0, gt=0, le=300)
    playback_session_idle_seconds: int = Field(default=600, ge=30, le=86_400)
    playback_default_bitrate_kbps: int = Field(default=6000, ge=100, le=200_000)
    playback_watched_threshold: float = Field(default=0.9, gt=0, le=1)
    playback_max_range_mib: int = Field(default=8, ge=1, le=256)
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    # Conversion to HLS for files a browser cannot play directly
    transcode_enabled: bool = True
    transcode_max_sessions: int = Field(default=1, ge=1, le=8)
    transcode_default_profile: Literal["1080p", "720p", "480p"] = "720p"
    # The largest quality offered at all. Lower it on a machine that cannot keep up.
    transcode_max_profile: Literal["1080p", "720p", "480p"] = "1080p"
    # How much CPU conversion yields to playback and the API. 0 removes the handicap;
    # negative values need privilege and are ignored without it.
    transcode_nice: int = Field(default=10, ge=-20, le=19)
    transcode_preset: Literal["ultrafast", "superfast", "veryfast", "faster", "fast", "medium"] = (
        "veryfast"
    )
    transcode_threads: int = Field(default=0, ge=0, le=64)  # 0 lets FFmpeg choose
    transcode_segment_seconds: int = Field(default=6, ge=2, le=12)
    transcode_segment_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    transcode_ahead_seconds: int = Field(default=120, ge=30, le=1800)
    transcode_max_cache_mib: int = Field(default=2048, ge=128)

    # Security
    enable_lan_access: bool = False
    local_auth_required: bool = True
    # Set by the Docker image only. Binding 0.0.0.0 is then confined by the
    # compose port mapping, which publishes to the host's loopback unless changed.
    app_in_container: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_exposure(self) -> Self:
        if self.enable_lan_access and not self.local_auth_required:
            raise ValueError(
                "ENABLE_LAN_ACCESS=true needs LOCAL_AUTH_REQUIRED=true. FrameFlow will not "
                "serve a network without device pairing."
            )
        if (
            not _is_loopback(self.app_host)
            and not self.app_in_container
            and not self.enable_lan_access
        ):
            pass  # binding to a non-loopback address no longer requires ENABLE_LAN_ACCESS
        return self

    @model_validator(mode="after")
    def _validate_provider_urls(self) -> Self:
        for name in (
            "tmdb_api_base_url",
            "tmdb_image_base_url",
            "tvmaze_api_base_url",
            "tvmaze_image_base_url",
            "internet_archive_base_url",
        ):
            parts = urlsplit(getattr(self, name))
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError(f"{name.upper()} must be an absolute http(s) URL")
            if self.app_env == "production" and parts.scheme != "https":
                raise ValueError(f"{name.upper()} must use https in production")
        return self

    @model_validator(mode="after")
    def _validate_network(self) -> Self:
        for url in self.metadata_doh_urls:
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.netloc:
                raise ValueError("METADATA_DOH_URLS must be https URLs")
        if not self.metadata_doh_urls and self.metadata_dns != "system":
            raise ValueError("METADATA_DOH_URLS is empty; set METADATA_DNS=system instead")
        if self.metadata_proxy_url is not None:
            proxy = urlsplit(self.metadata_proxy_url.get_secret_value())
            if proxy.scheme not in {"http", "https"} or not proxy.hostname:
                raise ValueError("METADATA_PROXY_URL must be an http:// or https:// proxy URL")
        return self

    @model_validator(mode="after")
    def _validate_conversion(self) -> Self:
        order = ("480p", "720p", "1080p")
        if order.index(self.transcode_default_profile) > order.index(self.transcode_max_profile):
            raise ValueError(
                "TRANSCODE_DEFAULT_PROFILE cannot be larger than TRANSCODE_MAX_PROFILE"
            )
        return self

    @model_validator(mode="after")
    def _validate_buffers(self) -> Self:
        if self.playback_startup_buffer_seconds > self.playback_forward_buffer_seconds:
            raise ValueError(
                "PLAYBACK_STARTUP_BUFFER_SECONDS cannot exceed PLAYBACK_FORWARD_BUFFER_SECONDS"
            )
        return self

    @property
    def data_dir(self) -> Path:
        return self.app_data_dir.expanduser().resolve()

    @property
    def torrent_state_dir(self) -> Path:
        return self.data_dir / "torrent-state"

    @property
    def media_cache_dir(self) -> Path:
        return self.data_dir / "media-cache"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def hls_dir(self) -> Path:
        return self.data_dir / "hls"

    @property
    def artwork_dir(self) -> Path:
        return self.data_dir / "artwork"

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite+aiosqlite:///{self.data_dir / 'app.db'}"

    @property
    def tmdb_configured(self) -> bool:
        return self.tmdb_api_key is not None and bool(self.tmdb_api_key.get_secret_value())

    @property
    def trusted_hosts(self) -> frozenset[str]:
        return frozenset({*LOOPBACK_NAMES, *(h.lower() for h in self.allowed_hosts)})


@lru_cache
def get_settings() -> Settings:
    return Settings()
