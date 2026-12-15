from __future__ import annotations

import asyncio
import time

from app.api.routes_reports import event_stream
from app.db import connect, transaction
from app.domain.audit import bump_change, current_change_seq
from tests.helpers import item_for


def test_pin_login_me_logout_and_http_only_cookie(client_factory):
    client = client_factory()
    assert client.get("/api/auth/me").json() == {"authenticated": False}
    assert client.get("/api/meta").status_code == 401

    bad = client.post("/api/auth/login", json={"user_id": "ravi", "pin": "9999", "tablet_id": "TAB-C2"})
    assert bad.status_code == 401
    assert bad.json()["code"] == "invalid_credentials"

    no_tablet = client.post("/api/auth/login", json={"user_id": "ravi", "pin": "1111"})
    assert no_tablet.status_code == 422
    assert no_tablet.json()["code"] == "tablet_required"
    unknown_tablet = client.post(
        "/api/auth/login", json={"user_id": "ravi", "pin": "1111", "tablet_id": "TAB-C9"}
    )
    assert unknown_tablet.status_code == 422
    assert unknown_tablet.json()["code"] == "unknown_tablet"

    response = client.post(
        "/api/auth/login", json={"user_id": "ravi", "pin": "1111", "tablet_id": "TAB-C2"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["user"] == {"id": "ravi", "name": "Ravi", "role": "operator"}
    assert body["tablet"] == {"id": "TAB-C2", "cell_id": "C2"}
    assert body["redirect"] == "/tablet"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie

    me = client.get("/api/auth/me").json()
    assert me["user"]["name"] == "Ravi"
    assert client.get("/api/meta").status_code == 200

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").json() == {"authenticated": False}
    assert client.get("/api/meta").status_code == 401


def test_supervisor_and_manager_redirect_targets(client_factory, login):
    anitha = client_factory()
    login(anitha, "anitha", "4444")
    assert anitha.get("/api/auth/me").json()["redirect"] == "/supervisor"
    assert anitha.get("/api/auth/me").json()["tablet"] is None
    anitha.post("/api/auth/logout")

    suresh = client_factory()
    login(suresh, "suresh", "5555")
    assert suresh.get("/api/auth/me").json()["redirect"] == "/live"
    assert suresh.get("/api/auth/me").json()["user"]["role"] == "manager"


def test_login_is_rate_limited_after_five_failures(client_factory):
    client = client_factory()
    for _ in range(5):
        response = client.post("/api/auth/login", json={"user_id": "karthik", "pin": "0000", "tablet_id": "TAB-C1"})
        assert response.status_code == 401
    blocked = client.post("/api/auth/login", json={"user_id": "karthik", "pin": "3333", "tablet_id": "TAB-C1"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    # Other users are not blocked by Karthik's failures.
    other = client.post("/api/auth/login", json={"user_id": "ravi", "pin": "1111", "tablet_id": "TAB-C2"})
    assert other.status_code == 200


def test_mutating_api_requires_client_header_but_login_does_not(env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="http://testserver") as client:
        login = client.post("/api/auth/login", json={"user_id": "anitha", "pin": "4444"})
        assert login.status_code == 200  # login is exempt from the header check
        no_header = client.post("/api/shifts/signoff", json={"business_date": "2026-11-10", "shift": "B"})
        assert no_header.status_code == 403
        assert no_header.json()["code"] == "missing_client_header"
        with_header = client.post(
            "/api/shifts/signoff",
            json={"business_date": "2026-11-10", "shift": "B"},
            headers={"X-Requested-With": "downtime-log"},
        )
        assert with_header.status_code == 200


def test_meta_and_tablet_defaults_do_not_explode_with_open_stop(client_factory, login):
    anitha = client_factory()
    login(anitha, "anitha", "4444")
    meta = anitha.get("/api/meta").json()
    assert meta["default_date"] == "2026-11-10"
    assert meta["default_shift"] == "A"
    assert "2026-11-10" in meta["dates"] and "2026-11-11" in meta["dates"]
    assert len(meta["dates"]) <= 4
    assert len(meta["selections"]) <= 6
    assert meta["shifts"][0]["window"] == "06:00–14:00"

    ravi = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    state = ravi.get("/api/tablet/state")
    assert state.status_code == 200, state.text
    data = state.json()
    assert data["defaulted"] is True
    assert data["date"] == "2026-11-10" and data["shift"] == "B"
    assert data["tablet"]["id"] == "TAB-C2"
    assert data["cell"]["id"] == "C2"
    assert [m["id"] for m in data["machines"]] == ["M05", "M06", "M07", "M08"]
    assert {o["id"] for o in data["operators"]} == {"ravi", "meena", "karthik"}
    assert item_for(data["report"], "S-1004")["machine_id"] == "M05"
    # TAB-C2 sees no data from other cells.
    assert all(i["cell_id"] == "C2" for i in data["report"]["items"])


def test_healthz_root_auth_options_and_pages(client_factory):
    client = client_factory()
    assert client.get("/healthz").json()["ok"] is True
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 307 and home.headers["location"] == "/login"
    login_page = client.get("/login")
    assert login_page.status_code == 200 and 'id="login-form"' in login_page.text
    for path, marker in (
        ("/tablet", 'id="stop-list"'),
        ("/supervisor", 'id="wb-segments"'),
        ("/live", 'id="live-drivers"'),
    ):
        page = client.get(path)
        assert page.status_code == 200 and marker in page.text
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers["service-worker-allowed"] == "/"
    assert "no-cache" in sw.headers["cache-control"]
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert "manifest+json" in manifest.headers["content-type"]
    assert manifest.json()["start_url"] == "/tablet"
    for asset in ("/static/style.css", "/static/common.js", "/static/tablet.js", "/static/supervisor.js", "/static/live.js", "/static/login.js", "/static/icons/icon-192.png", "/static/icons/icon-512.png"):
        assert client.get(asset).status_code == 200

    options = client.get("/api/auth/options").json()
    assert {u["id"] for u in options["users"]} == {"ravi", "meena", "karthik", "anitha", "suresh"}
    assert all("pin" not in u for u in options["users"])
    assert [t["id"] for t in options["tablets"]] == [f"TAB-C{i}" for i in range(1, 7)]


def test_sse_requires_auth_and_streams_initial_then_change_refresh(env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="http://testserver") as client:
        assert client.get("/api/events").status_code == 401
        login = client.post("/api/auth/login", json={"user_id": "anitha", "pin": "4444"})
        assert login.status_code == 200

    conn = connect(env)
    try:
        initial = current_change_seq(conn)
    finally:
        conn.close()

    class FakeRequest:
        async def is_disconnected(self):
            return False

    async def scenario():
        generator = event_stream(FakeRequest(), initial)
        first = await anext(generator)
        assert "retry: 2000" in first
        assert "event: refresh" in first
        assert f'"seq": {initial}' in first

        conn2 = connect(env)
        try:
            with transaction(conn2):
                bump_change(conn2)
        finally:
            conn2.close()

        second = await asyncio.wait_for(anext(generator), timeout=3)
        assert "event: refresh" in second
        assert f'"seq": {initial + 1}' in second
        await generator.aclose()

    asyncio.run(scenario())


def test_ingest_api_validates_json_and_updates_report(client_factory, login):
    anitha = client_factory()
    ravi = client_factory()
    login(anitha, "anitha", "4444")
    login(ravi, "ravi", "1111", "TAB-C2")

    forbidden = ravi.post(
        "/api/ingest",
        json={"stops": [{"stop_id": "S-9001", "machine": "M04", "start": "2026-11-10T07:00:00+05:30", "end": "2026-11-10T07:10:00+05:30"}]},
    )
    assert forbidden.status_code == 403

    invalid = anitha.post(
        "/api/ingest",
        json={"stops": [{"stop_id": "S-9001", "machine": "M04", "start": "not-a-date", "end": None}]},
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "invalid_stop"

    ingested = anitha.post(
        "/api/ingest",
        json={"stops": [{"stop_id": "S-9001", "machine": "M04", "start": "2026-11-10T07:00:00+05:30", "end": "2026-11-10T07:10:00+05:30"}]},
    )
    assert ingested.status_code == 200, ingested.text
    assert ingested.json()["ingested"] == 1
    repeat = anitha.post(
        "/api/ingest",
        json={"stops": [{"stop_id": "S-9001", "machine": "M04", "start": "2026-11-10T07:00:00+05:30", "end": "2026-11-10T07:10:00+05:30"}]},
    )
    assert repeat.json()["unchanged"] == 1
    report = anitha.get("/api/reports/shift?date=2026-11-10&shift=A").json()["report"]
    assert item_for(report, "S-9001")["seconds"] == 10 * 60
    assert report["total_seconds"] == 90 * 60
    assert anitha.get("/api/workbench?date=2026-11-10&shift=A").json()["integrity"]["valid"] is True
