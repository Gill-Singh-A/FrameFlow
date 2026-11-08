"""Backups of what matters, and restoring one while FrameFlow is stopped.

A backup holds the database (library, sources, progress, settings, paired devices),
the torrent state (torrent files, magnet links, resume data, tracker credentials), and
optionally the artwork cache. Downloaded media and converted segments are disposable,
so they are left out. The database is copied with SQLite's online backup API, which
is safe while the server is writing to it; copying a live WAL database file is not.

Restoring replaces the database and torrent state, and needs the server stopped: the
running server holds a lock in the data directory, and restore refuses while it is
held. Nothing is deleted: the replaced files move to `pre-restore-<time>/`.
"""

from __future__ import annotations

import fcntl
import io
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any

from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url

from app import __version__
from app.core.config import Settings
from app.db.session import alembic_config, run_migrations

FORMAT = 1
# Backups made before the rename to FrameFlow are called lantern-backup-…; they still
# list, download, and restore.
NAME = re.compile(r"^(?:frameflow|lantern)-backup-\d{8}T\d{6}Z(?:-\d+)?\.tar\.gz$")
MANIFEST = "manifest.json"
DATABASE = "app.db"
ALLOWED_DIRECTORIES = ("torrent-state", "artwork")
MAX_MEMBER_BYTES = 2 * 1024**3
MAX_MEMBERS = 200_000
LOCK_FILE = ".frameflow.lock"


class BackupError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class BackupInfo:
    name: str
    size_bytes: int
    created_at: datetime
    app_version: str | None
    schema_revision: str | None
    includes: list[str]


def database_path(settings: Settings) -> Path:
    url = make_url(settings.resolved_database_url)
    if not url.drivername.startswith("sqlite") or not url.database:
        raise BackupError("Backups support the SQLite database only.")
    return Path(url.database).expanduser().resolve()


def _schema(path: Path) -> str | None:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        try:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.Error:
            return None
    return str(row[0]) if row else None


def create_backup(settings: Settings, *, include_artwork: bool = False) -> BackupInfo:
    directory = settings.backups_dir
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    name = f"frameflow-backup-{stamp}.tar.gz"
    counter = 1
    while (directory / name).exists():
        counter += 1
        name = f"frameflow-backup-{stamp}-{counter}.tar.gz"

    with tempfile.TemporaryDirectory(dir=directory, prefix=".building-") as scratch:
        copy = Path(scratch) / DATABASE
        source = sqlite3.connect(database_path(settings))
        target = sqlite3.connect(copy)
        try:
            with target:
                source.backup(target)
        finally:
            source.close()
            target.close()
        schema = _schema(copy)
        includes = ["database", "torrent-state"] + (["artwork"] if include_artwork else [])
        manifest = {
            "format": FORMAT,
            "app_version": __version__,
            "schema_revision": schema,
            "created_at": datetime.now(UTC).isoformat(),
            "includes": includes,
        }
        partial = Path(scratch) / "archive.partial"
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            data = json.dumps(manifest, indent=2).encode()
            entry = tarfile.TarInfo(MANIFEST)
            entry.size, entry.mode = len(data), 0o600
            tar.addfile(entry, io.BytesIO(data))
            tar.add(copy, DATABASE)
            for folder in ("torrent-state", *(["artwork"] if include_artwork else [])):
                root = settings.data_dir / folder
                if root.is_dir():
                    tar.add(root, folder, filter=_regular_only)
        final = directory / name
        os.replace(partial, final)
    return info(final)


def _regular_only(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
    return member if member.isfile() or member.isdir() else None


def _read_manifest(tar: tarfile.TarFile) -> dict[str, Any]:
    try:
        member = tar.getmember(MANIFEST)
    except KeyError as exc:
        raise BackupError("This is not a FrameFlow backup: it has no manifest.") from exc
    handle: IO[bytes] | None = tar.extractfile(member)
    if handle is None or member.size > 64 * 1024:
        raise BackupError("The backup manifest is unreadable.")
    try:
        manifest = json.loads(handle.read())
    except ValueError as exc:
        raise BackupError("The backup manifest is unreadable.") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("This backup was made by an incompatible version of FrameFlow.")
    return manifest


def info(path: Path) -> BackupInfo:
    try:
        with tarfile.open(path, "r:gz") as tar:
            manifest = _read_manifest(tar)
    except (tarfile.TarError, OSError) as exc:
        raise BackupError("The backup archive is damaged.") from exc
    created = manifest.get("created_at")
    try:
        when = datetime.fromisoformat(created) if isinstance(created, str) else None
    except ValueError:
        when = None
    includes = manifest.get("includes")
    return BackupInfo(
        name=path.name,
        size_bytes=path.stat().st_size,
        created_at=when or datetime.fromtimestamp(path.stat().st_mtime, UTC),
        app_version=str(manifest.get("app_version") or "") or None,
        schema_revision=str(manifest.get("schema_revision") or "") or None,
        includes=[str(i) for i in includes] if isinstance(includes, list) else [],
    )


def list_backups(settings: Settings) -> list[BackupInfo]:
    directory = settings.backups_dir
    if not directory.is_dir():
        return []
    found = []
    for path in directory.iterdir():
        if NAME.match(path.name) and path.is_file():
            try:
                found.append(info(path))
            except BackupError:
                continue
    return sorted(found, key=lambda b: b.created_at, reverse=True)


def backup_path(settings: Settings, name: str) -> Path:
    if not NAME.match(name):
        raise BackupError("That backup does not exist.")
    path = settings.backups_dir / name
    if not path.is_file():
        raise BackupError("That backup does not exist.")
    return path


# --- restore ---------------------------------------------------------------------


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Only the files a backup contains, under the expected names, and nothing else:
    no links, devices, absolute paths, or `..`."""
    members = tar.getmembers()
    if len(members) > MAX_MEMBERS:
        raise BackupError("The backup has too many files.")
    accepted = []
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or "\\" in member.name:
            raise BackupError(f"The backup contains an unsafe path: {member.name[:80]}")
        if not (member.isfile() or member.isdir()):
            raise BackupError(f"The backup contains a link or special file: {member.name[:80]}")
        if member.size > MAX_MEMBER_BYTES:
            raise BackupError("A file in the backup is too large.")
        top = path.parts[0] if path.parts else ""
        if member.name in {MANIFEST, DATABASE} or top in ALLOWED_DIRECTORIES:
            accepted.append(member)
        else:
            raise BackupError(f"The backup contains an unexpected file: {member.name[:80]}")
    return accepted


class DataLock:
    """Held by the running server. Restore needs it free."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / LOCK_FILE
        self._handle: IO[str] | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = open(self.path, "a")  # noqa: SIM115  (held for the lock's lifetime)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None


def restore_backup(settings: Settings, archive: Path) -> Path:
    """Restores a backup. Returns where the replaced data was moved."""
    lock = DataLock(settings.data_dir)
    if not lock.acquire():
        raise BackupError("FrameFlow is running. Stop it before restoring a backup.")
    try:
        return _restore(settings, archive)
    finally:
        lock.release()


def _restore(settings: Settings, archive: Path) -> Path:
    data = settings.data_dir
    database = database_path(settings)
    try:
        tar = tarfile.open(archive, "r:gz")  # noqa: SIM115  (closed by the with below)
    except (tarfile.TarError, OSError) as exc:
        raise BackupError("The backup archive is damaged or not a backup.") from exc
    with tar, tempfile.TemporaryDirectory(dir=data, prefix=".restoring-") as scratch:
        _read_manifest(tar)  # refuses archives from an incompatible format
        members = _safe_members(tar)
        if DATABASE not in {m.name for m in members}:
            raise BackupError("The backup has no database.")
        tar.extractall(scratch, members=members, filter="data")
        staged = Path(scratch)
        restored_db = staged / DATABASE
        try:
            with sqlite3.connect(restored_db) as connection:
                healthy = connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            schema = _schema(restored_db)
        except sqlite3.DatabaseError:
            healthy = False
        if not healthy:
            raise BackupError("The database in the backup is damaged.")
        if schema is not None and schema not in known_revisions(settings):
            raise BackupError(
                f"The backup's schema ({schema[:40]}) is unknown to this FrameFlow. It may be "
                "from a newer version: upgrade FrameFlow first."
            )

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = data / f"pre-restore-{stamp}"
        aside.mkdir(mode=0o700)
        for suffix in ("", "-wal", "-shm"):
            current = database.with_name(database.name + suffix)
            if current.exists():
                shutil.move(current, aside / current.name)
        restored_dirs = [d for d in ALLOWED_DIRECTORIES if (staged / d).is_dir()]
        for folder in restored_dirs:
            if (data / folder).exists():
                shutil.move(data / folder, aside / folder)
            shutil.move(staged / folder, data / folder)
        shutil.move(restored_db, database)
        os.chmod(database, 0o600)
        # Bring an older backup's schema up to date now, so failures show here.
        run_migrations(settings.resolved_database_url)
    return aside


def known_revisions(settings: Settings) -> set[str]:
    script = ScriptDirectory.from_config(alembic_config(settings.resolved_database_url))
    return {revision.revision for revision in script.walk_revisions()}
