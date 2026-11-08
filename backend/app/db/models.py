"""Persistence model.

`MediaItem` is the single browsable title. Series-specific structure hangs off it
through `Season` and `Episode`. A documentary is modelled by `is_documentary` plus
`media_type`, so both films (`documentary`) and documentary series (`series`) work.

Artwork columns hold provider-scoped artwork references, not URLs or paths; see
`app/services/artwork.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

LOCAL_PROFILE_ID = "00000000-0000-4000-8000-000000000001"


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Profile(Base):
    """One local profile in v1; the foreign keys keep household profiles possible."""

    __tablename__ = "profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    display_name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MediaItem(Timestamped, Base):
    __tablename__ = "media_items"
    __table_args__ = (
        UniqueConstraint("metadata_provider", "metadata_external_id"),
        Index("ix_media_items_type_created", "media_type", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    media_type: Mapped[str] = mapped_column(String(20))
    is_documentary: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    title: Mapped[str] = mapped_column(String(500))
    original_title: Mapped[str | None] = mapped_column(String(500))
    overview: Mapped[str | None] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(Date)
    year: Mapped[int | None] = mapped_column(Integer, index=True)
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    genres_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    languages_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    credits_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    poster_cache_key: Mapped[str | None] = mapped_column(String(600))
    backdrop_cache_key: Mapped[str | None] = mapped_column(String(600))
    age_rating: Mapped[str | None] = mapped_column(String(32))
    external_rating: Mapped[float | None] = mapped_column(Float)
    external_rating_source: Mapped[str | None] = mapped_column(String(64))
    external_rating_retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_provider: Mapped[str | None] = mapped_column(String(32))
    metadata_external_id: Mapped[str | None] = mapped_column(String(64))
    metadata_match_confidence: Mapped[float | None] = mapped_column(Float)
    # Lower-cased, accent-folded titles and people, for local search.
    search_text: Mapped[str] = mapped_column(Text, default="")

    seasons: Mapped[list[Season]] = relationship(
        back_populates="media_item",
        cascade="all, delete-orphan",
        order_by="Season.season_number",
    )


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (UniqueConstraint("media_item_id", "season_number"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    media_item_id: Mapped[str] = mapped_column(ForeignKey("media_items.id", ondelete="CASCADE"))
    season_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(500))
    overview: Mapped[str | None] = mapped_column(Text)
    air_date: Mapped[date | None] = mapped_column(Date)
    poster_cache_key: Mapped[str | None] = mapped_column(String(600))
    metadata_external_id: Mapped[str | None] = mapped_column(String(64))

    media_item: Mapped[MediaItem] = relationship(back_populates="seasons")
    episodes: Mapped[list[Episode]] = relationship(
        back_populates="season",
        cascade="all, delete-orphan",
        order_by="Episode.episode_number",
    )


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("season_id", "episode_number"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    season_id: Mapped[str] = mapped_column(ForeignKey("seasons.id", ondelete="CASCADE"))
    episode_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(500))
    overview: Mapped[str | None] = mapped_column(Text)
    air_date: Mapped[date | None] = mapped_column(Date)
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    still_cache_key: Mapped[str | None] = mapped_column(String(600))
    metadata_external_id: Mapped[str | None] = mapped_column(String(64))

    season: Mapped[Season] = relationship(back_populates="episodes")


class MediaSource(Timestamped, Base):
    """An authorized place to get a title.

    `source_reference` is deliberately non-sensitive. Magnets and `.torrent` files can
    carry tracker passkeys, so they live in private files under `torrent-state/`.
    """

    __tablename__ = "media_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    media_item_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_items.id", ondelete="SET NULL"), index=True
    )
    provider_id: Mapped[str] = mapped_column(String(32))
    source_kind: Mapped[str] = mapped_column(String(20))
    display_name: Mapped[str] = mapped_column(String(300))
    source_reference: Mapped[str] = mapped_column(String(200))
    authorization_state: Mapped[str] = mapped_column(String(24))
    rights_confirmation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rights_statement: Mapped[str | None] = mapped_column(String(200))
    rights_url: Mapped[str | None] = mapped_column(String(500))
    info_hash: Mapped[str] = mapped_column(String(64), unique=True)
    piece_length: Mapped[int | None] = mapped_column(Integer)
    total_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    file_count: Mapped[int | None] = mapped_column(Integer)
    hidden_file_count: Mapped[int] = mapped_column(Integer, default=0)
    availability_status: Mapped[str] = mapped_column(String(24))
    status_message: Mapped[str | None] = mapped_column(String(300))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_match_confidence: Mapped[float | None] = mapped_column(Float)

    files: Mapped[list[TorrentFile]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="TorrentFile.relative_path",
    )
    media_item: Mapped[MediaItem | None] = relationship()


class TorrentFile(Base):
    """A playable or subtitle file. Other files in a torrent are only counted."""

    __tablename__ = "torrent_files"
    __table_args__ = (UniqueConstraint("media_source_id", "torrent_file_index"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    media_source_id: Mapped[str] = mapped_column(ForeignKey("media_sources.id", ondelete="CASCADE"))
    torrent_file_index: Mapped[int] = mapped_column(Integer)
    relative_path: Mapped[str] = mapped_column(String(4096))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    media_kind: Mapped[str] = mapped_column(String(16))
    parsed_title: Mapped[str | None] = mapped_column(String(300))
    parsed_year: Mapped[int | None] = mapped_column(Integer)
    parsed_season: Mapped[int | None] = mapped_column(Integer)
    parsed_episode: Mapped[int | None] = mapped_column(Integer)
    episode_id: Mapped[str | None] = mapped_column(ForeignKey("episodes.id", ondelete="SET NULL"))
    is_selected: Mapped[bool] = mapped_column(Boolean, default=False)

    source: Mapped[MediaSource] = relationship(back_populates="files")


class PlaybackSession(Base):
    """A record of one viewing. The live state is held in memory by the playback service."""

    __tablename__ = "playback_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    media_item_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_items.id", ondelete="SET NULL")
    )
    media_source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL")
    )
    torrent_file_id: Mapped[str | None] = mapped_column(
        ForeignKey("torrent_files.id", ondelete="SET NULL")
    )
    episode_id: Mapped[str | None] = mapped_column(ForeignKey("episodes.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_position_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    direct_play_or_transcode: Mapped[str] = mapped_column(String(16), default="direct")
    transcode_profile: Mapped[str | None] = mapped_column(String(32))
    diagnostics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class MyListEntry(Base):
    __tablename__ = "my_list_entries"

    profile_id: Mapped[str] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    media_item_id: Mapped[str] = mapped_column(
        ForeignKey("media_items.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlaybackProgress(Base):
    __tablename__ = "playback_progress"
    __table_args__ = (
        # NULLs are distinct in SQLite unique constraints, so movies need their own index.
        Index(
            "uq_progress_movie",
            "profile_id",
            "media_item_id",
            unique=True,
            sqlite_where=text("episode_id IS NULL"),
        ),
        Index(
            "uq_progress_episode",
            "profile_id",
            "episode_id",
            unique=True,
            sqlite_where=text("episode_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    media_item_id: Mapped[str] = mapped_column(ForeignKey("media_items.id", ondelete="CASCADE"))
    episode_id: Mapped[str | None] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"))
    position_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    is_watched: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class MetadataCacheEntry(Base):
    """Provider responses retained so that search survives a provider outage."""

    __tablename__ = "metadata_cache"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    payload_json: Mapped[Any] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Timestamped, Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    subject_id: Mapped[str | None] = mapped_column(String(36))
    error_summary: Mapped[str | None] = mapped_column(String(500))


class PairedDevice(Base):
    """A browser on the LAN that proved it saw a pairing code. Only a SHA-256 of its
    token is stored, so a copy of the database cannot be used to sign in."""

    __tablename__ = "paired_devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_address: Mapped[str | None] = mapped_column(String(64))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PairingCode(Base):
    """A short-lived, single-use code. Stored hashed, like device tokens."""

    __tablename__ = "pairing_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
