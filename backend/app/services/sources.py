"""Source lifecycle: import, inspect, select, match, and remove.

Import is offline, apart from fetching a catalog's own `.torrent`. Contact with a swarm
happens only through `start_inspection`, which the user triggers explicitly, and it
downloads metadata only. Matching a title never starts anything.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError
from app.core.logging import get_logger
from app.db.models import Episode, MediaItem, MediaSource, PlaybackSession, Season, TorrentFile
from app.domain.enums import JobKind, MediaType
from app.domain.filenames import ParsedName, parse_release_path
from app.domain.matching import MatchQuery, is_auto_accept
from app.domain.sources import (
    USER_PROVIDER_ID,
    AuthorizationState,
    Availability,
    SourceKind,
    ensure_startable,
)
from app.providers.catalog.registry import CatalogRegistry
from app.providers.metadata.base import Candidate
from app.providers.resilient import ProviderError
from app.services import library
from app.services.artwork import ArtworkService, schedule_artwork
from app.services.jobs import JobRunner
from app.services.metadata import MetadataService, ProviderOutcome
from app.torrent.engine import (
    MetadataTimeoutError,
    TorrentEngine,
    TorrentEngineError,
    TorrentHandle,
    TorrentInput,
    TorrentStatus,
)
from app.torrent.parser import ParsedTorrent, parse_torrent
from app.torrent.validation import ParsedMagnet, TorrentLimits, TorrentValidationError, parse_magnet

log = get_logger(__name__)

# A best match must beat the runner-up by this much to be accepted without asking.
AUTO_MATCH_MARGIN = 0.1

_STATUS_BY_CODE = {
    "invalid_torrent": 422,
    "invalid_magnet": 422,
    "unsafe_torrent_path": 422,
    "torrent_too_many_files": 422,
    "torrent_too_big": 422,
    "torrent_too_large": 413,
}


def _rejected(error: TorrentValidationError) -> AppError:
    return AppError(error.code, error.message, _STATUS_BY_CODE.get(error.code, 422))


def _write_private(path: Path, data: bytes) -> None:
    temporary = path.with_name(f"{path.name}.part")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    temporary.replace(path)


def best_guess(source: MediaSource) -> tuple[ParsedName, MediaType | None]:
    videos = sorted(
        (f for f in source.files if f.media_kind == "video"),
        key=lambda f: f.size_bytes,
        reverse=True,
    )
    if videos:
        parsed = parse_release_path(videos[0].relative_path)
        if parsed.title is None:
            parsed = parse_release_path(source.display_name)
    else:
        parsed = parse_release_path(source.display_name)
    has_episodes = any(f.parsed_episode is not None for f in videos) or parsed.season is not None
    return parsed, MediaType.SERIES if has_episodes else None


class SourceService:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        engine: TorrentEngine,
        jobs: JobRunner,
        metadata: MetadataService,
        catalog: CatalogRegistry,
        artwork: ArtworkService,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.engine = engine
        self.jobs = jobs
        self.metadata = metadata
        self.catalog = catalog
        self.artwork = artwork
        # A torrent can serve a background download and a playback session at once.
        # Each says which files it needs; the engine gets the union, so neither one
        # narrows the other's selection.
        self._downloading: dict[str, frozenset[int]] = {}
        self._playback_files: dict[str, frozenset[int]] = {}
        self._selection_versions: dict[str, int] = {}
        self.limits = TorrentLimits(
            max_metadata_bytes=settings.torrent_max_metadata_bytes,
            max_files=settings.torrent_max_files,
            max_total_bytes=settings.torrent_max_total_gib * 1024**3,
            max_path_length=settings.torrent_max_path_length,
        )

    def _torrent_path(self, source_id: str) -> Path:
        return self.settings.torrent_state_dir / f"{source_id}.torrent"

    def _magnet_path(self, source_id: str) -> Path:
        return self.settings.torrent_state_dir / f"{source_id}.magnet"

    def _cache_path(self, source_id: str) -> Path:
        path = (self.settings.media_cache_dir / source_id).resolve()
        if path.parent != self.settings.media_cache_dir.resolve():
            raise AppError("invalid_source", "This source is not valid.", 400)
        return path

    async def recover(self) -> None:
        """An inspection cannot survive a restart, so it returns to waiting."""
        async with self.sessions() as session:
            await session.execute(
                update(MediaSource)
                .where(MediaSource.availability_status == Availability.INSPECTING)
                .values(
                    availability_status=Availability.PENDING_METADATA,
                    status_message="Inspection stopped when FrameFlow restarted.",
                )
            )
            await session.commit()

    @staticmethod
    def _statement() -> Select[MediaSource]:
        return select(MediaSource).options(
            selectinload(MediaSource.files), selectinload(MediaSource.media_item)
        )

    async def get(self, source_id: str) -> MediaSource:
        async with self.sessions() as session:
            source = await session.scalar(
                self._statement()
                .where(MediaSource.id == source_id)
                .execution_options(populate_existing=True)
            )
        if source is None:
            raise NotFoundError("source_not_found", "This source does not exist.")
        return source

    async def list_sources(
        self, *, page: int, page_size: int, media_id: str | None = None
    ) -> tuple[Sequence[MediaSource], int]:
        async with self.sessions() as session:
            base = self._statement()
            if media_id:
                base = base.where(MediaSource.media_item_id == media_id)
            total = await session.scalar(
                select(func.count()).select_from(base.with_only_columns(MediaSource.id).subquery())
            )
            rows = await session.scalars(
                base.order_by(MediaSource.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            return rows.all(), total or 0

    async def _require_media(self, session: AsyncSession, media_id: str | None) -> None:
        if media_id and await session.get(MediaItem, media_id) is None:
            raise NotFoundError("media_not_found", "This title is not in your library.")

    @staticmethod
    def _require_rights(confirmed: bool) -> datetime:
        if not confirmed:
            raise AppError(
                "rights_confirmation_required",
                "Confirm that you own or are authorized to access this media.",
                400,
            )
        return datetime.now(UTC)

    async def _existing(self, session: AsyncSession, info_hash: str) -> MediaSource | None:
        return await session.scalar(select(MediaSource).where(MediaSource.info_hash == info_hash))

    @staticmethod
    def _file_rows(parsed: ParsedTorrent) -> list[TorrentFile]:
        rows = []
        for file in parsed.files:
            name = parse_release_path(file.path)
            rows.append(
                TorrentFile(
                    torrent_file_index=file.index,
                    relative_path=file.path,
                    size_bytes=file.size_bytes,
                    media_kind=file.media_kind,
                    parsed_title=name.title[:300] if name.title else None,
                    parsed_year=name.year,
                    parsed_season=name.season,
                    parsed_episode=name.episode,
                )
            )
        return rows

    @staticmethod
    def _apply_manifest(source: MediaSource, parsed: ParsedTorrent) -> None:
        source.display_name = parsed.name
        source.piece_length = parsed.piece_length
        source.total_size_bytes = parsed.total_size_bytes
        source.file_count = parsed.file_count
        source.hidden_file_count = parsed.hidden_file_count
        source.availability_status = Availability.READY
        source.status_message = None
        source.last_checked_at = datetime.now(UTC)

    async def _store_parsed(
        self,
        parsed: ParsedTorrent,
        data: bytes,
        *,
        kind: SourceKind,
        provider_id: str,
        state: AuthorizationState,
        confirmed_at: datetime | None,
        rights_statement: str | None,
        rights_url: str | None,
        media_id: str | None,
    ) -> tuple[str, bool]:
        async with self.sessions() as session:
            await self._require_media(session, media_id)
            existing = await self._existing(session, parsed.info_hash)
            if existing:
                if media_id and existing.media_item_id is None:
                    existing_id = existing.id
                    await session.commit()
                    await self.attach(existing_id, media_id)
                    return existing_id, False
                return existing.id, False
            source = MediaSource(
                media_item_id=media_id,
                provider_id=provider_id,
                source_kind=kind,
                display_name=parsed.name,
                source_reference=f"btih:{parsed.info_hash}",
                authorization_state=state,
                rights_confirmation_at=confirmed_at,
                rights_statement=rights_statement,
                rights_url=rights_url,
                info_hash=parsed.info_hash,
                availability_status=Availability.READY,
                files=self._file_rows(parsed),
            )
            self._apply_manifest(source, parsed)
            session.add(source)
            await session.flush()
            source_id = source.id
            await asyncio.to_thread(_write_private, self._torrent_path(source_id), data)
            await session.commit()
        await self._after_manifest(source_id)
        log.info("source_imported", source_id=source_id, kind=str(kind))
        return source_id, True

    async def _after_manifest(self, source_id: str) -> None:
        source = await self.get(source_id)
        if source.media_item_id:
            await self.attach(source_id, source.media_item_id)
        else:
            await self.jobs.submit(
                JobKind.METADATA_MATCH, source_id, lambda: self._auto_match(source_id)
            )

    async def import_torrent(
        self, data: bytes, *, rights_confirmed: bool, media_id: str | None
    ) -> tuple[str, bool]:
        confirmed_at = self._require_rights(rights_confirmed)
        try:
            parsed = await asyncio.to_thread(parse_torrent, data, self.limits)
        except TorrentValidationError as exc:
            raise _rejected(exc) from exc
        return await self._store_parsed(
            parsed,
            data,
            kind=SourceKind.TORRENT_FILE,
            provider_id=USER_PROVIDER_ID,
            state=AuthorizationState.USER_SUPPLIED,
            confirmed_at=confirmed_at,
            rights_statement=None,
            rights_url=None,
            media_id=media_id,
        )

    async def import_magnet(
        self, uri: str, *, rights_confirmed: bool, media_id: str | None
    ) -> tuple[str, bool]:
        confirmed_at = self._require_rights(rights_confirmed)
        try:
            magnet: ParsedMagnet = parse_magnet(uri)
        except TorrentValidationError as exc:
            raise _rejected(exc) from exc
        async with self.sessions() as session:
            await self._require_media(session, media_id)
            existing = await self._existing(session, magnet.info_hash)
            if existing:
                if media_id and existing.media_item_id is None:
                    existing_id = existing.id
                    await session.commit()
                    await self.attach(existing_id, media_id)
                    return existing_id, False
                return existing.id, False
            source = MediaSource(
                media_item_id=media_id,
                provider_id=USER_PROVIDER_ID,
                source_kind=SourceKind.MAGNET,
                display_name=magnet.display_name or f"Magnet {magnet.info_hash[:12]}",
                source_reference=f"btih:{magnet.info_hash}",
                authorization_state=AuthorizationState.USER_SUPPLIED,
                rights_confirmation_at=confirmed_at,
                info_hash=magnet.info_hash,
                availability_status=Availability.PENDING_METADATA,
            )
            session.add(source)
            await session.flush()
            source_id = source.id
            await asyncio.to_thread(
                _write_private, self._magnet_path(source_id), magnet.canonical_uri().encode()
            )
            await session.commit()
        log.info("source_imported", source_id=source_id, kind="magnet")
        return source_id, True

    async def import_catalog(
        self, provider_id: str, catalog_source_id: str, *, media_id: str | None
    ) -> tuple[str, bool]:
        provider = self.catalog.get(provider_id)
        if provider is None:
            raise NotFoundError("catalog_not_enabled", "That catalog is not enabled.")
        try:
            candidate = await provider.get_source(catalog_source_id)
            if candidate is None:
                raise AppError(
                    "catalog_rights_unknown",
                    "That item does not declare an open license, so it can't be added.",
                    409,
                )
            data = await provider.fetch_torrent(
                catalog_source_id, self.settings.torrent_max_metadata_bytes
            )
        except ProviderError as exc:
            raise AppError(
                "provider_unavailable",
                f"{provider.display_name} is unavailable right now. {exc.message}",
                503,
            ) from exc
        try:
            parsed = await asyncio.to_thread(parse_torrent, data, self.limits)
        except TorrentValidationError as exc:
            raise _rejected(exc) from exc
        return await self._store_parsed(
            parsed,
            data,
            kind=SourceKind.CATALOG_TORRENT,
            provider_id=provider_id,
            state=AuthorizationState.AUTHORIZED_CATALOG,
            confirmed_at=None,
            rights_statement=candidate.rights_statement,
            rights_url=candidate.rights_url,
            media_id=media_id,
        )

    async def last_playback(self, source_ids: list[str]) -> dict[str, PlaybackSession]:
        """The most recent playback session of each source, for its health summary."""
        if not source_ids:
            return {}
        async with self.sessions() as session:
            rows = await session.scalars(
                select(PlaybackSession)
                .where(PlaybackSession.media_source_id.in_(source_ids))
                .order_by(PlaybackSession.started_at.desc())
            )
            latest: dict[str, PlaybackSession] = {}
            for row in rows:
                if row.media_source_id and row.media_source_id not in latest:
                    latest[row.media_source_id] = row
            return latest

    def web_seed_hosts(self, provider_id: str) -> frozenset[str]:
        """Direct HTTP fetching is for enabled catalogs only, never user torrents."""
        provider = self.catalog.get(provider_id)
        return provider.web_seed_hosts if provider is not None else frozenset()

    def effective_state(self, source: MediaSource) -> AuthorizationState:
        if source.provider_id != USER_PROVIDER_ID and self.catalog.get(source.provider_id) is None:
            return AuthorizationState.DISABLED
        return AuthorizationState(source.authorization_state)

    async def start_inspection(self, source_id: str) -> None:
        source = await self.get(source_id)
        ensure_startable(self.effective_state(source))
        if source.availability_status in {Availability.READY, Availability.INSPECTING}:
            return
        magnet = self._magnet_path(source_id)
        if not magnet.is_file():
            raise AppError("source_unusable", "This source's stored link is missing.", 409)
        await self._set_status(source_id, Availability.INSPECTING, None)
        await self.jobs.submit(
            JobKind.TORRENT_INSPECT, source_id, lambda: self._inspect(source_id, magnet)
        )

    async def _set_status(self, source_id: str, status: Availability, message: str | None) -> None:
        async with self.sessions() as session:
            await session.execute(
                update(MediaSource)
                .where(MediaSource.id == source_id)
                .values(
                    availability_status=status,
                    status_message=message,
                    last_checked_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def _inspect(self, source_id: str, magnet_path: Path) -> str | None:
        handle = TorrentHandle(source_id)
        try:
            uri = await asyncio.to_thread(magnet_path.read_text)
            handle = await self.engine.add_torrent(
                TorrentInput(source_id, self._cache_path(source_id), magnet_uri=uri)
            )
            info = await self.engine.inspect_torrent(
                handle, self.settings.torrent_metadata_timeout_seconds
            )
            parsed = await asyncio.to_thread(parse_torrent, info.torrent_bytes, self.limits)
            source = await self.get(source_id)
            if parsed.info_hash != source.info_hash:
                raise TorrentValidationError(
                    "invalid_torrent", "The metadata does not match this magnet link."
                )
            await asyncio.to_thread(
                _write_private, self._torrent_path(source_id), info.torrent_bytes
            )
            async with self.sessions() as session:
                row = await session.get(MediaSource, source_id)
                if row is None:
                    return "The source was removed during inspection."
                for file in self._file_rows(parsed):
                    file.media_source_id = source_id
                    session.add(file)
                self._apply_manifest(row, parsed)
                await session.commit()
        except MetadataTimeoutError as exc:
            await self._set_status(source_id, Availability.METADATA_TIMEOUT, exc.message)
            return exc.message
        except TorrentValidationError as exc:
            await self._set_status(source_id, Availability.REJECTED, exc.message)
            return exc.message
        except TorrentEngineError as exc:
            await self._set_status(source_id, Availability.FAILED, exc.message)
            return exc.message
        finally:
            # Metadata is all an inspection wants, so the swarm is left straight away.
            if self.engine.is_active(handle.key):
                await self.engine.remove(handle)
        await self._after_manifest(source_id)
        return None

    async def select_files(self, source_id: str, indices: list[int]) -> None:
        wanted = set(indices)
        async with self.sessions() as session:
            source = await session.scalar(self._statement().where(MediaSource.id == source_id))
            if source is None:
                raise NotFoundError("source_not_found", "This source does not exist.")
            if source.availability_status != Availability.READY:
                raise AppError(
                    "source_not_inspected", "Inspect this source before choosing files.", 409
                )
            known = {file.torrent_file_index for file in source.files}
            if not wanted <= known:
                raise AppError("invalid_file_selection", "Those files are not selectable.", 422)
            by_index = {file.torrent_file_index: file for file in source.files}
            if wanted and not any(by_index[i].media_kind == "video" for i in wanted):
                raise AppError("invalid_file_selection", "Choose at least one video file.", 422)
            for file in source.files:
                file.is_selected = file.torrent_file_index in wanted
            await session.commit()
        if self.engine.is_active(source_id):
            await self.engine.select_files(TorrentHandle(source_id), sorted(wanted))

    async def attach(self, source_id: str, media_id: str, confidence: float | None = None) -> None:
        async with self.sessions() as session:
            await self._require_media(session, media_id)
            source = await session.scalar(self._statement().where(MediaSource.id == source_id))
            if source is None:
                raise NotFoundError("source_not_found", "This source does not exist.")
            source.media_item_id = media_id
            if confidence is not None:
                source.metadata_match_confidence = confidence
            rows = await session.execute(
                select(Season.season_number, Episode.episode_number, Episode.id)
                .join(Episode, Episode.season_id == Season.id)
                .where(Season.media_item_id == media_id)
            )
            episodes = {(season, number): episode for season, number, episode in rows}
            # Numbers from the name decide this. Torrent order is not episode order.
            for file in source.files:
                file.episode_id = episodes.get((file.parsed_season or 0, file.parsed_episode or 0))
            await session.commit()

    async def remap_for_media(self, media_id: str) -> None:
        async with self.sessions() as session:
            ids = await session.scalars(
                select(MediaSource.id).where(MediaSource.media_item_id == media_id)
            )
            source_ids = list(ids)
        for source_id in source_ids:
            await self.attach(source_id, media_id)

    async def attach_from_provider(self, source_id: str, provider: str, external_id: str) -> None:
        await self.get(source_id)
        details = await self.metadata.details(provider, external_id)
        async with self.sessions() as session:
            item, created = await library.add_from_details(session, details)
            media_id = item.id
        if created:
            await schedule_artwork(self.jobs, self.artwork, media_id, library.artwork_refs(details))
        await self.attach(source_id, media_id, 1.0)

    async def candidates(
        self, source_id: str, query: str | None
    ) -> tuple[list[tuple[Candidate, float]], list[ProviderOutcome]]:
        source = await self.get(source_id)
        guess, media_type = best_guess(source)
        title = query or guess.title or source.display_name
        scored, outcomes = await self.metadata.candidates_for(
            title, MatchQuery(title, None if query else guess.year, media_type)
        )
        return scored, outcomes

    async def _auto_match(self, source_id: str) -> str | None:
        source = await self.get(source_id)
        if source.media_item_id:
            return None
        guess, media_type = best_guess(source)
        if not guess.title:
            return "No title could be read from the file names."
        scored, _ = await self.metadata.candidates_for(
            guess.title, MatchQuery(guess.title, guess.year, media_type)
        )
        if not scored:
            return "No metadata candidates were found."
        best, confidence = scored[0]
        runner_up = scored[1][1] if len(scored) > 1 else 0.0
        if not is_auto_accept(confidence) or confidence - runner_up < AUTO_MATCH_MARGIN:
            async with self.sessions() as session:
                await session.execute(
                    update(MediaSource)
                    .where(MediaSource.id == source_id)
                    .values(metadata_match_confidence=confidence)
                )
                await session.commit()
            return "The best match was not certain enough to accept automatically."
        try:
            details = await self.metadata.details(best.provider, best.external_id)
        except AppError:
            return "Metadata could not be fetched."
        async with self.sessions() as session:
            item, created = await library.add_from_details(session, details, confidence=confidence)
            media_id = item.id
        if created:
            await schedule_artwork(self.jobs, self.artwork, media_id, library.artwork_refs(details))
        await self.attach(source_id, media_id, confidence)
        return None

    def _resume_path(self, source_id: str) -> Path:
        return self.settings.torrent_state_dir / f"{source_id}.resume"

    def is_downloading(self, source_id: str) -> bool:
        return source_id in self._downloading

    def selection_version(self, source_id: str) -> int:
        """Changes whenever the engine's file selection for a source is rewritten.

        Rewriting file priorities resets piece priorities, so playback reapplies its
        window when this moves.
        """
        return self._selection_versions.get(source_id, 0)

    async def _apply_selection(self, source_id: str) -> None:
        wanted = self._downloading.get(source_id, frozenset()) | self._playback_files.get(
            source_id, frozenset()
        )
        if not wanted or not self.engine.is_active(source_id):
            return
        await self.engine.select_files(TorrentHandle(source_id), sorted(wanted))
        self._selection_versions[source_id] = self.selection_version(source_id) + 1

    async def claim_for_playback(self, source_id: str, file_indices: list[int]) -> None:
        """Playback needs these files; a running download keeps its own as well."""
        self._playback_files[source_id] = frozenset(file_indices)
        await self._apply_selection(source_id)

    async def release_playback(self, source_id: str, *, keep_download: bool = True) -> bool:
        """Playback is done with this source. Returns True when a background download
        still uses the torrent, so the caller must leave it in the engine."""
        self._playback_files.pop(source_id, None)
        if not keep_download:
            self._downloading.pop(source_id, None)
        if source_id not in self._downloading or not self.engine.is_active(source_id):
            return False
        # Playback's read deadlines and window would otherwise outlive it.
        try:
            await self.engine.clear_deadlines(TorrentHandle(source_id))
            await self._apply_selection(source_id)
        except TorrentEngineError:
            log.warning("download_selection_failed", source_id=source_id)
        return True

    async def start_download(self, source_id: str) -> None:
        """Activates the torrent and selects video files for background download."""
        source = await self.get(source_id)
        ensure_startable(self.effective_state(source))
        if source.availability_status != Availability.READY:
            raise AppError("source_not_ready", "This source is not ready yet.", 409)
        torrent_path = self._torrent_path(source_id)
        resume_path = self._resume_path(source_id)
        cache = self._cache_path(source_id)

        def load() -> tuple[bytes, bytes | None]:
            resume = resume_path.read_bytes() if resume_path.is_file() and cache.is_dir() else None
            return torrent_path.read_bytes(), resume

        try:
            torrent, resume = await asyncio.to_thread(load)
        except OSError as exc:
            raise AppError(
                "source_unusable", "This source's torrent file is missing.", 409
            ) from exc

        handle = TorrentHandle(source_id)
        video_indices = frozenset(
            f.torrent_file_index for f in source.files if f.media_kind == "video"
        )
        playing = source_id in self._playback_files
        try:
            await self.engine.add_torrent(
                TorrentInput(
                    source_id,
                    cache,
                    torrent_bytes=torrent,
                    resume_data=resume,
                    web_seed_hosts=self.web_seed_hosts(source.provider_id),
                )
            )
            self._downloading[source_id] = video_indices
            await self._apply_selection(source_id)
        except TorrentEngineError as exc:
            self._downloading.pop(source_id, None)
            # A playing session owns the torrent too, so it stays.
            if self.engine.is_active(source_id) and not playing:
                await self.engine.remove(handle)
            status_code = 409 if exc.code == "torrent_sessions_full" else 503
            raise AppError(exc.code, exc.message, status_code) from exc

        log.info("download_started", source_id=source_id)

    async def stop_download(self, source_id: str, *, keep_active: bool = False) -> None:
        """Stops the background download, saving resume data for later.

        When *keep_active* is true the torrent stays in the engine (another
        consumer, such as a playback session, is using it).
        """
        self._downloading.pop(source_id, None)
        if not self.engine.is_active(source_id):
            return
        if keep_active or source_id in self._playback_files:
            # Playback goes on with only the files it needs.
            try:
                await self._apply_selection(source_id)
            except TorrentEngineError:
                log.warning("download_selection_failed", source_id=source_id)
            log.info("download_stopped", source_id=source_id)
            return
        handle = TorrentHandle(source_id)
        resume = await self.engine.remove(handle)
        if resume:
            await asyncio.to_thread(_write_private, self._resume_path(source_id), resume)
        log.info("download_stopped", source_id=source_id)

    async def download_status(self, source_id: str) -> TorrentStatus | None:
        """Returns live torrent status when the source is active in the engine."""
        if not self.engine.is_active(source_id):
            return None
        try:
            return await self.engine.get_status(TorrentHandle(source_id))
        except TorrentEngineError:
            return None

    async def remove(self, source_id: str, *, delete_data: bool) -> None:
        source = await self.get(source_id)
        if source.availability_status == Availability.INSPECTING:
            raise AppError("source_busy", "This source is being inspected. Try again shortly.", 409)
        if self.engine.is_active(source_id):
            if self.is_downloading(source_id) and source_id not in self._playback_files:
                await self.stop_download(source_id)
            else:
                raise AppError("source_busy", "This source is in use. Try again shortly.", 409)
        async with self.sessions() as session:
            row = await session.get(MediaSource, source_id)
            if row is not None:
                await session.delete(row)
                await session.commit()

        def clean() -> None:
            self._torrent_path(source_id).unlink(missing_ok=True)
            self._magnet_path(source_id).unlink(missing_ok=True)
            if delete_data:
                shutil.rmtree(self._cache_path(source_id), ignore_errors=True)

        await asyncio.to_thread(clean)
