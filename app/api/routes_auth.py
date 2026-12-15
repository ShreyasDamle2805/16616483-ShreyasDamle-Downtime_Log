"""PIN login, logout, session identity and metadata."""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, Request, Response

from ..config import SESSION_HOURS, cookie_secure
from ..db import transaction
from ..domain.audit import bump_change
from ..domain.meta import build_meta
from ..errors import DomainError
from ..security import hash_token, new_session_token, verify_pin
from .deps import (
    SESSION_COOKIE,
    get_db,
    get_session,
    optional_session,
    session_public,
)
from .models import LoginRequest

router = APIRouter(prefix="/api", tags=["auth"])

_FAILURES: dict[str, list[float]] = defaultdict(list)
_WINDOW_SECONDS = 300
_MAX_FAILURES = 5


def _rate_key(request: Request, user_id: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}|{user_id}"


def _check_rate(key: str, now_float: float) -> None:
    recent = [t for t in _FAILURES[key] if now_float - t < _WINDOW_SECONDS]
    _FAILURES[key] = recent
    if len(recent) >= _MAX_FAILURES:
        raise DomainError(
            "rate_limited",
            "Too many failed PIN attempts. Wait five minutes and try again.",
            429,
        )


def _record_failure(key: str, now_float: float) -> None:
    _FAILURES[key] = [t for t in _FAILURES[key] if now_float - t < _WINDOW_SECONDS]
    _FAILURES[key].append(now_float)


@router.get("/auth/options")
def auth_options(conn: sqlite3.Connection = Depends(get_db)):
    users = conn.execute(
        "SELECT id, name, role FROM users WHERE active = 1 ORDER BY CASE role "
        "WHEN 'operator' THEN 0 WHEN 'supervisor' THEN 1 ELSE 2 END, name"
    ).fetchall()
    tablets = conn.execute(
        "SELECT id, cell_id, label FROM tablets WHERE active = 1 ORDER BY id"
    ).fetchall()
    return {
        "users": [dict(row) for row in users],
        "tablets": [dict(row) for row in tablets],
    }


@router.post("/auth/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    now_float = time.time()
    key = _rate_key(request, body.user_id)
    _check_rate(key, now_float)
    user = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (body.user_id,)).fetchone()
    if user is None or not verify_pin(body.pin, user["pin_salt"], user["pin_hash"]):
        _record_failure(key, now_float)
        raise DomainError("invalid_credentials", "Name or PIN is incorrect.", 401)
    _FAILURES.pop(key, None)

    tablet_id = (body.tablet_id or "").strip() or None
    if user["role"] == "operator" and not tablet_id:
        raise DomainError(
            "tablet_required",
            "Operators must sign in on a named shared tablet.",
            422,
        )
    tablet = None
    if tablet_id:
        tablet = conn.execute(
            "SELECT * FROM tablets WHERE id = ? AND active = 1", (tablet_id,)
        ).fetchone()
        if tablet is None:
            raise DomainError("unknown_tablet", "Unknown or inactive tablet.", 422)

    token = new_session_token()
    token_hash = hash_token(token)
    expires_at = now + SESSION_HOURS * 3600
    with transaction(conn):
        conn.execute(
            "INSERT INTO sessions(token_hash, user_id, tablet_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_hash, user["id"], tablet_id, now, expires_at),
        )
        bump_change(conn)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_HOURS * 3600,
        httponly=True,
        secure=cookie_secure(),
        samesite="lax",
        path="/",
    )
    session = {
        "token_hash": token_hash,
        "user_id": user["id"],
        "user_name": user["name"],
        "role": user["role"],
        "tablet_id": tablet_id,
        "tablet_cell_id": tablet["cell_id"] if tablet else None,
        "created_at": now,
        "expires_at": expires_at,
    }
    return session_public(session)


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    session: dict | None = Depends(optional_session),
    conn: sqlite3.Connection = Depends(get_db),
):
    if session is not None:
        with transaction(conn):
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (int(time.time()), session["token_hash"]),
            )
            bump_change(conn)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(session: dict | None = Depends(optional_session)):
    return session_public(session)


@router.get("/meta")
def meta(
    session: dict = Depends(get_session),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    data = build_meta(conn, now)
    data["session"] = session_public(session)
    return data
