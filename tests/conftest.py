from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "downtime-test.db"))
    monkeypatch.setenv("APP_SECRET", "unit-test-audit-secret")
    monkeypatch.setenv("COOKIE_SECURE", "0")

    from app.api import routes_auth
    from app.db import connect, reset_database

    target = reset_database(Path(os.environ["APP_DB_PATH"]), seed=True)
    routes_auth._FAILURES.clear()
    conn = connect(target)
    conn.close()
    yield target
    routes_auth._FAILURES.clear()


@pytest.fixture()
def db(env):
    from app.db import connect

    conn = connect(env)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def client_factory(env):
    from fastapi.testclient import TestClient

    from app.main import app

    clients = []

    def _make():
        client = TestClient(app, base_url="http://testserver")
        client.headers.update({"X-Requested-With": "downtime-log"})
        client.__enter__()
        clients.append(client)
        return client

    yield _make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture()
def client(client_factory):
    return client_factory()


@pytest.fixture()
def login():
    def _login(client, user_id: str, pin: str, tablet_id: str | None = None):
        response = client.post(
            "/api/auth/login",
            json={"user_id": user_id, "pin": pin, "tablet_id": tablet_id},
        )
        assert response.status_code == 200, response.text
        return response.json()

    return _login
