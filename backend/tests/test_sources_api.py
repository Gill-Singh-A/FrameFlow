from __future__ import annotations

import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import MediaSource
from app.providers.catalog.base import CatalogQuery
from app.providers.catalog.internet_archive import InternetArchiveProvider, rights_statement
from app.providers.catalog.registry import build_catalog_registry
from app.providers.resilient import ProviderError, ResilientClient
from app.torrent.engine import (
    EngineDiagnostics,
    MetadataTimeoutError,
    TorrentHandle,
    TorrentInfo,
    TorrentInput,
    TorrentStatus,
)
from app.torrent.libtorrent_engine import EngineOptions, LibtorrentEngine
from tests.conftest import Harness
from tests.fake_upstream import FakeUpstream
from tests.torrent_fixtures import (
    Fixture,
    LocalSeeder,
    build_fixture,
    craft_torrent,
    multi_file_info,
)

MAGNET = f"magnet:?xt=urn:btih:{'a' * 40}&dn=A+Film&tr=https://tracker.example/passkey123/announce"
TORRENT_TYPE = {"content-type": "application/x-bittorrent"}


class RecordingEngine:
    """Fails loudly if anything contacts a swarm when it should not."""

    def __init__(self, info: bytes | None = None) -> None:
        self.added: list[TorrentInput] = []
        self.info = info
        self.removed: list[str] = []
        self.active: set[str] = set()

    async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
        self.added.append(source)
        self.active.add(source.key)
        return TorrentHandle(source.key)

    async def inspect_torrent(self, handle: TorrentHandle, timeout_seconds: float) -> TorrentInfo:
        if self.info is None:
            raise MetadataTimeoutError
        return TorrentInfo(self.info)

    async def select_files(self, handle: TorrentHandle, file_indices: list[int]) -> None:
        raise AssertionError("no torrent should be active")

    async def get_status(self, handle: TorrentHandle) -> TorrentStatus:
        raise AssertionError

    async def pause(self, handle: TorrentHandle) -> None:
        raise AssertionError

    async def resume(self, handle: TorrentHandle) -> None:
        raise AssertionError

    async def remove(self, handle: TorrentHandle, *, delete_data: bool = False) -> bytes | None:
        self.removed.append(handle.key)
        self.active.discard(handle.key)
        return None

    async def diagnostics(self) -> EngineDiagnostics:
        return EngineDiagnostics("2.1.1", False, False, None, len(self.active))

    async def close(self) -> None:
        return None

    def is_active(self, key: str) -> bool:
        return key in self.active


@pytest.fixture
def engine() -> RecordingEngine:
    return RecordingEngine()


@pytest.fixture
def fixture(tmp_path: Path) -> Fixture:
    return build_fixture(tmp_path / "seed")


@pytest.fixture
def start(harness: Harness, engine: RecordingEngine) -> Callable[..., Any]:
    def begin(**overrides: Any) -> Any:
        return harness(engine_factory=lambda _: engine, **overrides)

    return begin


async def upload(
    client: httpx.AsyncClient, data: bytes, *, rights: bool = True, media_id: str | None = None
) -> httpx.Response:
    params: dict[str, Any] = {"rights_confirmed": str(rights).lower()}
    if media_id:
        params["media_id"] = media_id
    return await client.post(
        "/api/v1/sources/import/torrent", content=data, params=params, headers=TORRENT_TYPE
    )


async def magnet(
    client: httpx.AsyncClient, uri: str = MAGNET, rights: bool = True
) -> httpx.Response:
    return await client.post(
        "/api/v1/sources/import/magnet", json={"magnet_uri": uri, "rights_confirmed": rights}
    )


async def source(client: httpx.AsyncClient, source_id: str) -> dict[str, Any]:
    body: dict[str, Any] = (await client.get(f"/api/v1/sources/{source_id}")).json()
    return body


async def add_title(client: httpx.AsyncClient, external_id: str = "movie/603") -> str:
    response = await client.post(
        "/api/v1/media", json={"provider": "tmdb", "external_id": external_id}
    )
    media_id: str = response.json()["id"]
    return media_id


async def test_rights_confirmation_is_required(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        for response in (
            await upload(app.client, fixture.torrent, rights=False),
            await magnet(app.client, rights=False),
        ):
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "rights_confirmation_required"
        assert (await app.client.get("/api/v1/sources")).json()["total"] == 0


async def test_torrent_import_is_offline_and_records_consent(
    start: Any, engine: RecordingEngine, fixture: Fixture
) -> None:
    async with start() as app:
        response = await upload(app.client, fixture.torrent)
        assert response.status_code == 201
        body = await source(app.client, response.json()["id"])
    assert engine.added == []
    assert body["authorization_state"] == "user_supplied"
    assert body["rights_confirmation_at"]
    assert body["availability_status"] == "ready"
    assert body["provider_name"] == "You"
    assert body["hidden_file_count"] == 2
    assert {f["media_kind"] for f in body["files"]} == {"video", "subtitle"}
    assert not any(f["path"].endswith((".exe", ".txt")) for f in body["files"])
    assert not any(f["is_selected"] for f in body["files"])


async def test_magnet_import_never_contacts_a_swarm(start: Any, engine: RecordingEngine) -> None:
    async with start() as app:
        response = await magnet(app.client)
        assert response.status_code == 201
        body = await source(app.client, response.json()["id"])
    assert engine.added == []
    assert body["availability_status"] == "pending_metadata"
    assert body["display_name"] == "A Film"
    assert body["files"] == []


async def test_tracker_credentials_stay_out_of_api_and_database(start: Any) -> None:
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        assert "passkey123" not in (await app.client.get(f"/api/v1/sources/{source_id}")).text
        async with app.container.sessions() as session:
            row = await session.scalar(select(MediaSource))
            assert row is not None
            assert "passkey123" not in " ".join(str(v) for v in vars(row).values())
            assert row.source_reference == f"btih:{'a' * 40}"
        sidecar = app.container.settings.torrent_state_dir / f"{source_id}.magnet"
        assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
        raw = (app.container.settings.data_dir / "app.db").read_bytes()
        assert b"passkey123" not in raw


async def test_reimport_is_idempotent(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        first = await upload(app.client, fixture.torrent)
        second = await upload(app.client, fixture.torrent)
        again = await magnet(app.client, fixture.magnet)
    assert second.status_code == 200
    assert second.json() == {"id": first.json()["id"], "created": False}
    assert again.json()["id"] == first.json()["id"]


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"garbage", "invalid_torrent"),
        (craft_torrent(multi_file_info([[b"..", b"evil.mp4"]])), "unsafe_torrent_path"),
    ],
)
async def test_bad_torrents_are_refused_and_leave_nothing(
    start: Any, data: bytes, code: str
) -> None:
    async with start() as app:
        response = await upload(app.client, data)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == code
        assert (await app.client.get("/api/v1/sources")).json()["total"] == 0
        assert not list(app.container.settings.torrent_state_dir.iterdir())


async def test_oversized_upload_is_stopped(start: Any) -> None:
    async with start(torrent_max_metadata_bytes=2048) as app:
        response = await upload(app.client, b"x" * 4096)
    assert response.status_code == 413


async def test_bad_magnet_error_does_not_echo_input(start: Any) -> None:
    async with start() as app:
        response = await magnet(app.client, "magnet:?xt=urn:btih:secret-looking-value")
    assert response.status_code == 422
    assert "secret-looking" not in response.text


async def test_cross_site_import_is_blocked(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        response = await app.client.post(
            "/api/v1/sources/import/torrent",
            content=fixture.torrent,
            params={"rights_confirmed": "true"},
            headers={**TORRENT_TYPE, "Origin": "https://attacker.example"},
        )
    assert response.status_code == 403


async def test_import_to_unknown_title_is_refused(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        response = await upload(
            app.client, fixture.torrent, media_id="00000000-0000-4000-8000-00000000abcd"
        )
    assert response.status_code == 404


async def test_inspection_timeout_is_explained_and_can_retry(
    start: Any, engine: RecordingEngine
) -> None:
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        response = await app.client.post(f"/api/v1/sources/{source_id}/inspect")
        assert response.status_code == 202
        await app.container.jobs.wait_idle()
        body = await source(app.client, source_id)
        assert body["availability_status"] == "metadata_timeout"
        assert "No peer" in body["status_message"]
        assert engine.removed == [source_id]  # the swarm is left after an inspection

        await app.client.post(f"/api/v1/sources/{source_id}/inspect")
        await app.container.jobs.wait_idle()
        assert len(engine.added) == 2


async def test_inspection_rejects_mismatched_metadata(
    start: Any, engine: RecordingEngine, fixture: Fixture
) -> None:
    engine.info = fixture.torrent  # valid torrent, wrong info hash for MAGNET
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        await app.client.post(f"/api/v1/sources/{source_id}/inspect")
        await app.container.jobs.wait_idle()
        body = await source(app.client, source_id)
    assert body["availability_status"] == "rejected"
    assert body["files"] == []


async def test_inspection_rejects_hostile_swarm_metadata(
    start: Any, engine: RecordingEngine
) -> None:
    engine.info = craft_torrent(multi_file_info([[b"..", b"evil.mp4"]]))
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        await app.client.post(f"/api/v1/sources/{source_id}/inspect")
        await app.container.jobs.wait_idle()
        assert (await source(app.client, source_id))["availability_status"] == "rejected"


async def test_unverified_source_never_reaches_the_engine(
    start: Any, engine: RecordingEngine
) -> None:
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        async with app.container.sessions() as session:
            row = await session.get(MediaSource, source_id)
            assert row is not None
            row.authorization_state = "unverified"
            await session.commit()
        response = await app.client.post(f"/api/v1/sources/{source_id}/inspect")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "source_not_authorized"
    assert engine.added == []


async def test_interrupted_inspection_recovers_after_restart(harness: Harness) -> None:
    engine = RecordingEngine()
    async with harness(engine_factory=lambda _: engine) as app:
        source_id = (await magnet(app.client)).json()["id"]
        async with app.container.sessions() as session:
            row = await session.get(MediaSource, source_id)
            assert row is not None
            row.availability_status = "inspecting"
            await session.commit()
    async with harness(engine_factory=lambda _: RecordingEngine()) as app:
        body = await source(app.client, source_id)
    assert body["availability_status"] == "pending_metadata"
    assert "restarted" in body["status_message"]


async def test_select_files_persists_without_engine(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        source_id = (await upload(app.client, fixture.torrent)).json()["id"]
        body = await source(app.client, source_id)
        video = next(f for f in body["files"] if f["path"].endswith(".mkv"))
        subtitle = next(f for f in body["files"] if f["media_kind"] == "subtitle")
        url = f"/api/v1/sources/{source_id}/select-files"
        response = await app.client.post(
            url, json={"file_indices": [video["index"], subtitle["index"]]}
        )
        assert response.status_code == 200
        selected = {f["index"] for f in response.json()["files"] if f["is_selected"]}
        assert selected == {video["index"], subtitle["index"]}

        hidden = await app.client.post(url, json={"file_indices": [999]})
        assert hidden.status_code == 422
        only_subtitle = await app.client.post(url, json={"file_indices": [subtitle["index"]]})
        assert only_subtitle.status_code == 422
        assert "video" in only_subtitle.json()["error"]["message"]


async def test_hidden_files_cannot_be_selected(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        source_id = (await upload(app.client, fixture.torrent)).json()["id"]
        indices = {f["index"] for f in (await source(app.client, source_id))["files"]}
        hidden = next(i for i in range(5) if i not in indices)
        response = await app.client.post(
            f"/api/v1/sources/{source_id}/select-files", json={"file_indices": [hidden]}
        )
    assert response.status_code == 422


async def test_selecting_before_inspection_is_refused(start: Any) -> None:
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        response = await app.client.post(
            f"/api/v1/sources/{source_id}/select-files", json={"file_indices": [0]}
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "source_not_inspected"


async def test_source_appears_on_its_title(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        media_id = await add_title(app.client)
        await upload(app.client, fixture.torrent, media_id=media_id)
        detail = (await app.client.get(f"/api/v1/media/{media_id}")).json()
    assert [s["media_id"] for s in detail["sources"]] == [media_id]
    assert detail["sources"][0]["media_title"] == "The Matrix"


async def test_files_map_to_episodes_by_name_not_by_order(start: Any, tmp_path: Path) -> None:
    info = multi_file_info([[b"Cosmos.S01E02.mkv"], [b"Cosmos.S01E01.mkv"], [b"Cosmos.S09E09.mkv"]])
    async with start() as app:
        media_id = await add_title(app.client, "tv/100")
        response = await upload(app.client, craft_torrent(info), media_id=media_id)
        body = await source(app.client, response.json()["id"])
        detail = (await app.client.get(f"/api/v1/media/{media_id}")).json()
    season = next(s for s in detail["seasons"] if s["season_number"] == 1)
    ids = {e["episode_number"]: e["id"] for e in season["episodes"]}
    mapped = {f["path"].rsplit("/")[-1]: f["episode_id"] for f in body["files"]}
    assert mapped == {
        "Cosmos.S01E01.mkv": ids[1],
        "Cosmos.S01E02.mkv": ids[2],
        "Cosmos.S09E09.mkv": None,
    }


async def test_confident_match_attaches_without_starting_anything(
    start: Any, engine: RecordingEngine, upstream: FakeUpstream
) -> None:
    info = multi_file_info([[b"The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"]])
    upstream.tmdb_search = upstream.tmdb_search[:1]
    upstream.tvmaze_search = []
    async with start() as app:
        source_id = (await upload(app.client, craft_torrent(info))).json()["id"]
        await app.container.jobs.wait_idle()
        body = await source(app.client, source_id)
    assert body["media_title"] == "The Matrix"
    assert body["metadata_match_confidence"] >= 0.9
    assert engine.added == []


async def test_uncertain_match_waits_for_the_user(start: Any, upstream: FakeUpstream) -> None:
    info = multi_file_info([[b"The.Matrix.mkv"]])  # no year, so not certain
    async with start() as app:
        source_id = (await upload(app.client, craft_torrent(info))).json()["id"]
        await app.container.jobs.wait_idle()
        body = await source(app.client, source_id)
        assert body["media_id"] is None
        candidates = (
            await app.client.get(f"/api/v1/sources/{source_id}/metadata/candidates")
        ).json()
        assert candidates["candidates"][0]["title"] == "The Matrix"
        response = await app.client.post(
            f"/api/v1/sources/{source_id}/attach",
            json={"provider": "tmdb", "external_id": "movie/603"},
        )
    assert response.status_code == 200
    assert response.json()["media_title"] == "The Matrix"
    assert response.json()["metadata_match_confidence"] == 1.0


async def test_matching_survives_a_provider_outage(start: Any, upstream: FakeUpstream) -> None:
    upstream.online = False
    info = multi_file_info([[b"The.Matrix.1999.mkv"]])
    async with start() as app:
        response = await upload(app.client, craft_torrent(info))
        await app.container.jobs.wait_idle()
        assert response.status_code == 201
        assert (await source(app.client, response.json()["id"]))["media_id"] is None


async def test_attach_requires_a_target(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        source_id = (await upload(app.client, fixture.torrent)).json()["id"]
        response = await app.client.post(f"/api/v1/sources/{source_id}/attach", json={})
    assert response.status_code == 422


async def test_remove_keeps_cached_data_unless_asked(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        settings = app.container.settings
        keep = (await upload(app.client, fixture.torrent)).json()["id"]
        (settings.media_cache_dir / keep).mkdir()
        (settings.media_cache_dir / keep / "payload").write_bytes(b"x")
        assert (await app.client.delete(f"/api/v1/sources/{keep}")).status_code == 204
        assert (settings.media_cache_dir / keep / "payload").exists()
        assert not (settings.torrent_state_dir / f"{keep}.torrent").exists()

        drop = (await upload(app.client, fixture.torrent)).json()["id"]
        (settings.media_cache_dir / drop).mkdir()
        await app.client.delete(f"/api/v1/sources/{drop}", params={"delete_data": "true"})
        assert not (settings.media_cache_dir / drop).exists()


async def test_active_source_cannot_be_removed(start: Any, engine: RecordingEngine) -> None:
    async with start() as app:
        source_id = (await magnet(app.client)).json()["id"]
        engine.active.add(source_id)
        response = await app.client.delete(f"/api/v1/sources/{source_id}")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "source_busy"
        engine.active.clear()


async def test_removing_a_title_keeps_its_source(start: Any, fixture: Fixture) -> None:
    async with start() as app:
        media_id = await add_title(app.client)
        source_id = (await upload(app.client, fixture.torrent, media_id=media_id)).json()["id"]
        await app.client.delete(f"/api/v1/media/{media_id}")
        assert (await source(app.client, source_id))["media_id"] is None


async def test_source_id_cannot_escape_cache(start: Any) -> None:
    async with start() as app:
        response = await app.client.delete("/api/v1/sources/..%2f..%2fetc")
    assert response.status_code in {404, 422}


async def test_settings_report_idle_engine(start: Any) -> None:
    async with start() as app:
        body = (await app.client.get("/api/v1/settings")).json()
    assert body["torrent_engine"]["running"] is False
    assert body["torrent_engine"]["max_active_sessions"] == 2


async def test_real_engine_stays_idle_through_import(harness: Harness, fixture: Fixture) -> None:
    """No peer port opens just because the app started or a torrent was imported."""
    async with harness() as app:
        await upload(app.client, fixture.torrent)
        await magnet(app.client)
        await app.container.jobs.wait_idle()
        state = await app.container.engine_torrent.diagnostics()
    assert state.running is False


async def test_magnet_inspection_end_to_end_with_real_swarm(
    harness: Harness, fixture: Fixture, tmp_path: Path
) -> None:
    """Phase 2 exit criterion: add, inspect, and select, with nothing downloaded."""
    seeder = LocalSeeder(fixture)
    engines: list[LibtorrentEngine] = []

    class LocalSwarmEngine(LibtorrentEngine):
        async def add_torrent(self, source: TorrentInput) -> TorrentHandle:
            handle = await super().add_torrent(source)
            self.connect_peer(handle, "127.0.0.1", seeder.port)
            return handle

    def factory(_: Settings) -> LibtorrentEngine:
        engines.append(
            LocalSwarmEngine(
                EngineOptions("127.0.0.1", 0, 2, 1024 * 1024, 0, 0, False, False, False)
            )
        )
        return engines[0]

    try:
        async with harness(engine_factory=factory, torrent_metadata_timeout_seconds=20) as app:
            source_id = (await magnet(app.client, fixture.magnet)).json()["id"]
            await app.client.post(f"/api/v1/sources/{source_id}/inspect")
            await app.container.jobs.wait_idle()
            body = await source(app.client, source_id)
            assert body["availability_status"] == "ready", body["status_message"]
            assert len(body["files"]) == 3
            video = next(f for f in body["files"] if f["path"].endswith(".mkv"))
            await app.client.post(
                f"/api/v1/sources/{source_id}/select-files",
                json={"file_indices": [video["index"]]},
            )
            assert not engines[0].is_active(source_id)
            cache = app.container.settings.media_cache_dir
            assert not [p for p in cache.rglob("*") if p.is_file()]
            assert (app.container.settings.torrent_state_dir / f"{source_id}.torrent").is_file()
        assert seeder.uploaded == 0
    finally:
        seeder.close()


class CatalogFake:
    def __init__(self, fixture_bytes: bytes = b"") -> None:
        self.torrent = fixture_bytes
        self.redirect: str | None = None
        self.requests: list[str] = []
        self.docs: list[dict[str, Any]] = [
            {
                "identifier": "open_film",
                "title": "Open Film",
                "year": "1929",
                "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/",
            },
            {"identifier": "no_license", "title": "No License"},
            {"identifier": "odd", "title": "Odd", "licenseurl": "https://example.com/mine"},
            {
                "identifier": "../evil",
                "title": "Evil",
                "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/",
            },
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if request.url.path == "/advancedsearch.php":
            return httpx.Response(200, json={"response": {"docs": self.docs}})
        if request.url.path.startswith("/metadata/"):
            identifier = request.url.path.rsplit("/", 1)[1]
            doc = next((d for d in self.docs if d["identifier"] == identifier), {})
            return httpx.Response(200, json={"metadata": doc})
        if request.url.path.endswith("_archive.torrent"):
            if self.redirect and request.url.host == "archive.org":
                return httpx.Response(302, headers={"location": self.redirect})
            return httpx.Response(200, content=self.torrent)
        return httpx.Response(404)


@pytest.fixture
def ia(fixture: Fixture) -> Iterator[InternetArchiveProvider]:
    fake = CatalogFake(fixture.torrent)
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    http = ResilientClient("internet_archive", client, timeout_seconds=1, requests_per_second=999)
    provider = InternetArchiveProvider("https://archive.org", http, client)
    provider.fake = fake  # type: ignore[attr-defined]
    yield provider


async def test_catalog_returns_only_declared_open_licenses(ia: InternetArchiveProvider) -> None:
    results = await ia.search(CatalogQuery("open film"))
    assert [(r.source_id, r.rights_statement, r.year) for r in results] == [
        ("open_film", "Public Domain Mark", 1929)
    ]


async def test_catalog_search_constrains_the_query(ia: InternetArchiveProvider) -> None:
    await ia.search(CatalogQuery('x") OR (mediatype:audio'))
    sent = ia.fake.requests[0]  # type: ignore[attr-defined]
    assert "OR+%28mediatype%3Aaudio" not in sent
    assert "licenseurl" in sent


async def test_catalog_item_without_license_is_unavailable(ia: InternetArchiveProvider) -> None:
    assert await ia.get_source("no_license") is None
    assert await ia.get_source("../../etc") is None


async def test_catalog_redirect_stays_on_catalog_hosts(ia: InternetArchiveProvider) -> None:
    ia.fake.redirect = "https://ia800.us.archive.org/0/items/x/x_archive.torrent"  # type: ignore[attr-defined]
    assert await ia.fetch_torrent("x", 10**6)
    for bad in (
        "https://evil.example/x",
        "https://archive.org.evil.example/x",
        "http://169.254.169.254/latest",
        "file:///etc/passwd",
    ):
        ia.fake.redirect = bad  # type: ignore[attr-defined]
        with pytest.raises(ProviderError):
            await ia.fetch_torrent("x", 10**6)


async def test_catalog_fetch_retries_a_failing_storage_node(fixture: Fixture) -> None:
    replies = iter(
        [
            httpx.Response(302, headers={"location": "https://bad.us.archive.org/x"}),
            httpx.Response(503),
            httpx.Response(200, content=fixture.torrent),
        ]
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: next(replies)))
    http = ResilientClient("internet_archive", client, timeout_seconds=1, requests_per_second=999)

    async def no_sleep(_: float) -> None:
        return None

    provider = InternetArchiveProvider("https://archive.org", http, client, no_sleep)
    assert await provider.fetch_torrent("x", 10**6) == fixture.torrent


async def test_catalog_fetch_gives_up_after_bounded_attempts() -> None:
    calls = 0

    def failing(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    client = httpx.AsyncClient(transport=httpx.MockTransport(failing))
    http = ResilientClient("internet_archive", client, timeout_seconds=1, requests_per_second=999)

    async def no_sleep(_: float) -> None:
        return None

    provider = InternetArchiveProvider("https://archive.org", http, client, no_sleep)
    with pytest.raises(ProviderError):
        await provider.fetch_torrent("x", 10**6)
    assert calls == 3


async def test_catalog_torrent_size_is_bounded(ia: InternetArchiveProvider) -> None:
    with pytest.raises(ProviderError) as caught:
        await ia.fetch_torrent("x", 8)
    assert caught.value.kind == "too_large"


@pytest.mark.parametrize(
    ("url", "label"),
    [
        ("http://creativecommons.org/publicdomain/zero/1.0/", "CC0 public-domain dedication"),
        ("https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"),
    ],
)
def test_rights_statement(url: str, label: str) -> None:
    assert rights_statement(url) == label


async def test_catalogs_are_off_by_default(start: Any) -> None:
    async with start() as app:
        providers = (await app.client.get("/api/v1/sources/providers")).json()
        assert providers == [
            {
                "id": "internet_archive",
                "display_name": "Internet Archive",
                "enabled": False,
                "source_policy": None,
            }
        ]
        results = (await app.client.get("/api/v1/sources/search", params={"q": "x"})).json()
        assert results == {"results": [], "unavailable": []}
        response = await app.client.post(
            "/api/v1/sources/import/catalog",
            json={"provider_id": "internet_archive", "source_id": "open_film"},
        )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "catalog_not_enabled"


def test_catalog_allow_list_has_no_unreviewed_adapters() -> None:
    registry = build_catalog_registry(
        Settings(_env_file=None), httpx.AsyncClient(transport=httpx.MockTransport(CatalogFake()))
    )
    assert set(registry.known) == {"internet_archive"}


async def test_catalog_import_records_declared_rights(
    start: Any, engine: RecordingEngine, fixture: Fixture, upstream: FakeUpstream
) -> None:
    upstream.route = CatalogFake(fixture.torrent)
    async with start(catalog_internet_archive_enabled=True) as app:
        found = (await app.client.get("/api/v1/sources/search", params={"q": "open"})).json()
        assert [r["source_id"] for r in found["results"]] == ["open_film"]
        response = await app.client.post(
            "/api/v1/sources/import/catalog",
            json={"provider_id": "internet_archive", "source_id": "open_film"},
        )
        assert response.status_code == 201, response.text
        body = await source(app.client, response.json()["id"])
        refused = await app.client.post(
            "/api/v1/sources/import/catalog",
            json={"provider_id": "internet_archive", "source_id": "no_license"},
        )
    assert body["authorization_state"] == "authorized_catalog"
    assert body["rights_statement"] == "Public Domain Mark"
    assert body["rights_confirmation_at"] is None
    assert engine.added == []
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "catalog_rights_unknown"


async def test_disabling_a_catalog_marks_its_sources_disabled(
    harness: Harness, fixture: Fixture, upstream: FakeUpstream
) -> None:
    upstream.route = CatalogFake(fixture.torrent)
    engine = RecordingEngine()
    async with harness(engine_factory=lambda _: engine, catalog_internet_archive_enabled=True) as a:
        source_id = (
            await a.client.post(
                "/api/v1/sources/import/catalog",
                json={"provider_id": "internet_archive", "source_id": "open_film"},
            )
        ).json()["id"]
    async with harness(engine_factory=lambda _: engine) as b:
        body = await source(b.client, source_id)
        response = await b.client.post(f"/api/v1/sources/{source_id}/inspect")
    assert body["authorization_state"] == "disabled"
    assert response.status_code == 403
