"""Persistence model.

`MediaItem` is the single browsable title. Series-specific structure hangs off it
through `Season` and `Episode`. A documentary is modelled by `is_documentary` plus
`media_type`, so both films (`documentary`) and documentary series (`series`) work.

Artwork columns hold provider-scoped artwork references, not URLs or paths; see
`app/services/artwork.py`. Source and torrent tables arrive with Phase 2.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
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
