"""Cache limits, backups and restore, and diagnostics."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tarfile
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from app.core.config import Settings
from app.services import backup
from app.services.cache import disk_usage
from tests.conftest import Harness, Running
from tests.fake_upstream import TMDB_KEY

MIB = 1024 * 1024


def fill(folder: Path, mib: int, age_hours: float) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "film.mkv").write_bytes(os.urandom(mib * MIB))
    stamp = time.time() - age_hours * 3600
    os.utime(folder, (stamp, stamp))
    return folder


def test_disk_usage_counts_allocated_bytes_not_sparse_size(tmp_path: Path) -> None:
    sparse = tmp_path / "sparse.mkv"
    with sparse.open("wb") as handle:
        handle.truncate(200 * MIB)  # a torrent file before its pieces arrive
        handle.write(b"x" * 4096)
    assert disk_usage(sparse) < MIB
    assert disk_usage(tmp_path) < MIB


async def test_cache_limit_evicts_oldest_inactive_first(harness: Harness) -> None:
    # A limit of 7 MiB, with 9 MiB cached across three titles: one eviction is enough.
    async with harness(playback_max_cache_gib=7 / 1024) as app:
        settings = app.container.settings
        root = settings.media_cache_dir
        oldest = fill(root / "11111111-1111-4111-8111-111111111111", 3, age_hours=48)
        playing = fill(root / "22222222-2222-4222-8222-222222222222", 3, age_hours=72)
        newest = fill(root / "33333333-3333-4333-8333-333333333333", 3, age_hours=1)
        resume = settings.torrent_state_dir / f"{oldest.name}.resume"
        resume.write_bytes(b"d4:infoe")
        engine = app.container.engine_torrent
        original = engine.is_active
        engine.is_active = lambda key: key == playing.name or original(key)  # type: ignore[method-assign]

        freed = await app.container.cache.enforce()
        assert freed >= 3 * MIB
        assert not oldest.exists() and not resume.exists()  # resume data went with it
        assert playing.exists(), "a torrent in use is never evicted, even the oldest"
        assert newest.exists()

        usage = (await app.client.get("/api/v1/cache")).json()
        assert usage["limit_bytes"] == 7 * MIB
        assert [s["source_id"] for s in usage["sources"]] == [newest.name, playing.name]
        assert [s["active"] for s in usage["sources"]] == [False, True]

        # Clear deletes everything not in use, and says what it skipped.
        cleared = (await app.client.post("/api/v1/cache/clear", json={})).json()
        assert cleared["skipped_in_use"] == 1 and cleared["freed_bytes"] >= 3 * MIB
        assert not newest.exists() and playing.exists()
        bad = await app.client.post("/api/v1/cache/clear", json={"source_id": "../x"})
        assert bad.status_code == 422


async def test_cache_limit_set_in_settings_persists_and_resets(harness: Harness) -> None:
    async with harness(playback_max_cache_gib=30) as app:
        usage = (await app.client.get("/api/v1/cache")).json()
        assert usage["limit_is_default"] is True
        assert usage["limit_bytes"] == usage["default_limit_bytes"] == 30 * 1024**3

        changed = await app.client.put("/api/v1/cache/limit", json={"limit_gib": 2.5})
        assert changed.status_code == 200
        assert changed.json()["limit_bytes"] == int(2.5 * 1024**3)
        assert changed.json()["limit_is_default"] is False
        assert app.container.cache.limit_bytes == int(2.5 * 1024**3)

        too_small = await app.client.put("/api/v1/cache/limit", json={"limit_gib": 0.5})
        assert too_small.status_code == 422

    async with harness(playback_max_cache_gib=30) as app:  # the same data, restarted
        assert (await app.client.get("/api/v1/cache")).json()["limit_bytes"] == int(2.5 * 1024**3)
        reset = (await app.client.put("/api/v1/cache/limit", json={"limit_gib": None})).json()
        assert reset["limit_is_default"] is True
        assert reset["limit_bytes"] == 30 * 1024**3


async def media_count(app: Running) -> int:
    count: int = (await app.client.get("/api/v1/media")).json()["total"]
    return count


async def test_backup_create_list_download_and_delete(harness: Harness) -> None:
    async with harness() as app:
        await app.client.post(
            "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
        )
        made = await app.client.post("/api/v1/backups", json={"include_artwork": True})
        assert made.status_code == 201, made.text
        name = made.json()["name"]
        assert made.json()["includes"] == ["database", "torrent-state", "artwork"]
        listed = (await app.client.get("/api/v1/backups")).json()
        assert [b["name"] for b in listed] == [name]
        path = app.container.settings.backups_dir / name
        assert oct(path.stat().st_mode & 0o777) == "0o600"

        download = await app.client.get(f"/api/v1/backups/{name}")
        assert download.status_code == 200
        assert "attachment" in download.headers["content-disposition"]
        with tarfile.open(fileobj=io.BytesIO(download.content), mode="r:gz") as tar:
            names = tar.getnames()
            manifest = json.loads(tar.extractfile("manifest.json").read())  # type: ignore[union-attr]
        assert "app.db" in names and manifest["schema_revision"] == "0004"
        assert TMDB_KEY not in download.content.decode("latin-1")

        for bad in ["../app.db", "frameflow-backup-x.tar.gz", "app.db"]:
            assert (await app.client.get(f"/api/v1/backups/{bad}")).status_code in {404, 422}
        assert (await app.client.delete(f"/api/v1/backups/{name}")).status_code == 204
        assert (await app.client.get("/api/v1/backups")).json() == []


async def test_restore_round_trip_moves_current_data_aside(
    harness: Harness, make_settings: Callable[..., Settings]
) -> None:
    async with harness() as app:
        await app.client.post(
            "/api/v1/media", json={"provider": "tmdb", "external_id": "movie/603"}
        )
        name = (await app.client.post("/api/v1/backups", json={})).json()["name"]
        settings = app.container.settings
        # The running server holds the data lock, so restore refuses.
        with pytest.raises(backup.BackupError, match="Stop it"):
            backup.restore_backup(settings, settings.backups_dir / name)
        # Then the library changes after the backup.
        item = (await app.client.get("/api/v1/media")).json()["items"][0]["id"]
        await app.client.delete(f"/api/v1/media/{item}")
        assert await media_count(app) == 0

    aside = backup.restore_backup(settings, settings.backups_dir / name)
    assert (aside / "app.db").exists(), "the replaced database is kept, not deleted"
    async with harness() as again:  # same data directory: make_settings reuses tmp_path
        assert await media_count(again) == 1


def hostile(tmp_path: Path, members: dict[str, bytes | str], name: str = "x.tar.gz") -> Path:
    archive = tmp_path / name
    with tarfile.open(archive, "w:gz") as tar:
        for member, content in members.items():
            info = tarfile.TarInfo(member)
            if isinstance(content, str):  # a link target
                info.type = tarfile.SYMTYPE
                info.linkname = content
                tar.addfile(info)
            else:
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
    return archive


def good_db(tmp_path: Path, revision: str = "0001") -> bytes:
    path = tmp_path / "made.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32))")
        connection.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
    data = path.read_bytes()
    path.unlink()
    return data


MANIFEST = json.dumps({"format": 1, "includes": ["database"]}).encode()


@pytest.mark.parametrize(
    ("members", "message"),
    [
        ({"app.db": b""}, "no manifest"),
        ({"manifest.json": b'{"format": 99}', "app.db": b""}, "incompatible"),
        ({"manifest.json": MANIFEST, "../../evil": b"x"}, "unsafe path"),
        ({"manifest.json": MANIFEST, "/etc/passwd": b"x"}, "unsafe path"),
        ({"manifest.json": MANIFEST, "torrent-state/link": "/etc/passwd"}, "link"),
        ({"manifest.json": MANIFEST, "app.db": b"", "media-cache/f.mkv": b"x"}, "unexpected"),
        ({"manifest.json": MANIFEST, "app.db": b"this is not sqlite"}, "damaged|database"),
        ({"manifest.json": MANIFEST}, "no database"),
    ],
)
def test_restore_refuses_hostile_or_broken_archives(
    tmp_path: Path,
    make_settings: Callable[..., Settings],
    members: dict[str, bytes | str],
    message: str,
) -> None:
    settings = make_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(backup.BackupError, match=message):
        backup.restore_backup(settings, hostile(tmp_path, members))
    assert not (Path("/etc/evil")).exists()
    assert not any(settings.data_dir.glob("pre-restore-*")), "nothing moved on a refusal"


def test_restore_refuses_a_backup_from_a_newer_schema(
    tmp_path: Path, make_settings: Callable[..., Settings]
) -> None:
    settings = make_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    archive = hostile(tmp_path, {"manifest.json": MANIFEST, "app.db": good_db(tmp_path, "9999")})
    with pytest.raises(backup.BackupError, match="newer version"):
        backup.restore_backup(settings, archive)


async def test_second_server_on_the_same_data_refuses_to_start(harness: Harness) -> None:
    async with harness():
        with pytest.raises(RuntimeError, match="Another FrameFlow"):
            async with harness():
                pass


async def test_diagnostics_report_and_export_hold_no_secrets(harness: Harness) -> None:
    async with harness() as app:
        report = (await app.client.get("/api/v1/diagnostics")).json()
        assert report["app"]["version"] and report["app"]["commit"]
        assert report["database"] == {"ok": True, "schema": "0004", "latest": "0004"}
        assert report["torrent_engine"]["running"] is False
        tmdb = next(p for p in report["providers"] if p["id"] == "tmdb")
        assert tmdb["configured"] is True and tmdb["paused_after_failures"] is False
        assert report["process"]["memory_bytes"] > 0
        assert report["metadata_network"]["dns"] == "auto"

        exported = await app.client.get("/api/v1/diagnostics/export")
        assert "attachment" in exported.headers["content-disposition"]
        assert TMDB_KEY not in exported.text
        assert str(app.container.settings.data_dir) not in exported.text


async def test_recent_problems_are_listed_without_secrets(harness: Harness) -> None:
    from app.core.logging import RECENT_PROBLEMS, get_logger

    RECENT_PROBLEMS.clear()
    async with harness() as app:
        get_logger("test").warning(
            "provider_failed", provider="tmdb", kind="timeout", api_key=TMDB_KEY
        )
        problems = (await app.client.get("/api/v1/diagnostics")).json()["recent_problems"]
    assert problems[0]["event"] == "provider_failed" and problems[0]["kind"] == "timeout"
    assert TMDB_KEY not in json.dumps(problems)


async def test_network_check_reports_each_provider(harness: Harness) -> None:
    async with harness() as app:
        results = (await app.client.post("/api/v1/diagnostics/network")).json()
    names = [r["name"] for r in results]
    assert names[:2] == ["TMDB API", "TMDB images"]
    assert all("reached" in r and "verdict" in r for r in results)


async def test_backups_from_before_the_rename_still_list(harness: Harness) -> None:
    async with harness() as app:
        name = (await app.client.post("/api/v1/backups", json={})).json()["name"]
        folder = app.container.settings.backups_dir
        old = name.replace("frameflow-backup-", "lantern-backup-")
        (folder / name).rename(folder / old)
        listed = (await app.client.get("/api/v1/backups")).json()
        assert [b["name"] for b in listed] == [old]
        assert (await app.client.get(f"/api/v1/backups/{old}")).status_code == 200
