"""LAN access: off by default, and when on, nothing without pairing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.core.middleware import DEVICE_COOKIE
from app.db.models import PairingCode
from tests.conftest import Harness, Running

LAN = {"enable_lan_access": True, "app_host": "0.0.0.0"}  # noqa: S104


async def code(app: Running) -> str:
    response = await app.client.post("/api/v1/auth/pairing-codes")
    assert response.status_code == 201, response.text
    value: str = response.json()["code"]
    return value


async def test_lan_off_by_default_trusts_the_local_browser_and_offers_no_pairing(
    harness: Harness,
) -> None:
    async with harness() as app:
        status = (await app.client.get("/api/v1/auth/status")).json()
        assert status == {"lan_enabled": False, "trusted": True, "local": True, "device": None}
        assert (await app.client.post("/api/v1/auth/pairing-codes")).status_code == 409
        assert (await app.client.get("/api/v1/media")).status_code == 200
        # With LAN access off, a LAN-style Host is a rebinding attempt.
        async with app.remote() as other:
            assert (await other.get("/api/v1/media")).status_code == 403


async def test_remote_clients_need_pairing_and_local_ones_do_not(harness: Harness) -> None:
    async with harness(**LAN) as app, app.remote() as phone:
        assert (await app.client.get("/api/v1/media")).status_code == 200  # this machine
        blocked = await phone.get("/api/v1/media")
        assert blocked.status_code == 401
        assert blocked.json()["error"]["code"] == "pairing_required"
        for path in ["/api/v1/playback/sessions/x/stream", "/api/v1/settings", "/api/v1/backups"]:
            assert (await phone.get(path)).status_code == 401, path
        # Liveness, pairing, and the web app's own files stay reachable.
        assert (await phone.get("/api/v1/health/live")).status_code == 200
        status = (await phone.get("/api/v1/auth/status")).json()
        assert status["lan_enabled"] and not status["trusted"] and not status["local"]
        assert (await phone.post("/api/v1/auth/pairing-codes")).status_code == 401


async def test_pairing_issues_a_cookie_that_works_until_revoked(harness: Harness) -> None:
    async with harness(**LAN) as app, app.remote() as phone:
        value = await code(app)
        assert len(value) == 9 and value[4] == "-"
        paired = await phone.post(
            "/api/v1/auth/pair", json={"code": value.lower().replace("-", " "), "name": "Phone"}
        )
        assert paired.status_code == 200, paired.text
        cookie = paired.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
        assert paired.json()["device"]["name"] == "Phone"
        assert (await phone.get("/api/v1/media")).status_code == 200
        assert (await phone.get("/api/v1/auth/status")).json()["trusted"] is True

        # The code worked once.
        again = await app.remote(address="192.168.1.30").post(
            "/api/v1/auth/pair", json={"code": value, "name": "Tablet"}
        )
        assert again.status_code == 403

        devices = (await phone.get("/api/v1/auth/devices")).json()
        assert [(d["name"], d["current"]) for d in devices] == [("Phone", True)]
        # Only a hash is stored: the token itself is nowhere in the database.
        token = phone.cookies[DEVICE_COOKIE]
        async with app.container.sessions() as session:
            from sqlalchemy import select

            from app.db.models import PairedDevice

            stored = (await session.scalars(select(PairedDevice))).one()
            assert stored.token_hash != token and len(stored.token_hash) == 64

        revoked = await app.client.delete(f"/api/v1/auth/devices/{devices[0]['id']}")
        assert revoked.status_code == 204
        assert (await phone.get("/api/v1/media")).status_code == 401


async def test_a_forged_or_tampered_cookie_is_refused(harness: Harness) -> None:
    async with harness(**LAN) as app, app.remote() as phone:
        phone.cookies.set(DEVICE_COOKIE, "made-up-token")
        assert (await phone.get("/api/v1/media")).status_code == 401
        phone.cookies.set(DEVICE_COOKIE, "x" * 5000)
        assert (await phone.get("/api/v1/media")).status_code == 401


async def test_expired_codes_and_guessing_fail(harness: Harness) -> None:
    async with harness(**LAN) as app:
        value = await code(app)
        async with app.container.sessions() as session:
            await session.execute(
                update(PairingCode).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await session.commit()
        async with app.remote() as phone:
            expired = await phone.post("/api/v1/auth/pair", json={"code": value, "name": "P"})
            assert expired.status_code == 403
            assert expired.json()["error"]["code"] == "pairing_code_invalid"

        # Guesses are rate-limited per address.
        fresh = await code(app)
        async with app.remote(address="192.168.1.66") as guesser:
            codes = [
                (
                    await guesser.post("/api/v1/auth/pair", json={"code": "AAAA-AAAA", "name": "x"})
                ).status_code
                for _ in range(6)
            ]
        assert codes[:5] == [403] * 5 and codes[5] == 429

        # Ten wrong guesses (from many addresses) void every live code.
        for n in range(10):
            async with app.remote(address=f"10.0.0.{n + 1}") as other:
                await other.post("/api/v1/auth/pair", json={"code": "BBBB-BBBB", "name": "x"})
        async with app.remote(address="192.168.1.99") as owner:
            late = await owner.post("/api/v1/auth/pair", json={"code": fresh, "name": "Mine"})
        assert late.status_code == 403


async def test_lan_hosts_and_origins(harness: Harness) -> None:
    async with harness(**LAN, allowed_hosts=["frameflow.home"]) as app:
        value = await code(app)
        async with app.remote() as phone:
            await phone.post("/api/v1/auth/pair", json={"code": value, "name": "Phone"})
            token = phone.cookies[DEVICE_COOKIE]
            # An IP-literal Host is fine on a LAN; a hostname must be listed.
            assert (await phone.get("/api/v1/media")).status_code == 200
            assert (
                await phone.get("/api/v1/media", headers={"Host": "evil.example"})
            ).status_code == 403
            # Writes must come from the page's own origin.
            cross = await phone.post(
                "/api/v1/my-list",
                headers={"Origin": "http://192.168.1.77:8096"},
                json={},
            )
            assert cross.status_code == 403
            assert cross.json()["error"]["code"] == "origin_not_allowed"
        async with app.remote(host="frameflow.home:8096") as named:
            named.cookies.set(DEVICE_COOKIE, token)
            assert (await named.get("/api/v1/media")).status_code == 200
