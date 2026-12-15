"""Database, authentication and role dependencies for API routes."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Generator

from fastapi import Depends, Request

from ..db import connect
from ..errors import DomainError
from ..security import hash_token

SESSION_COOKIE = "dt_session"


def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def optional_session(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    token_hash = hash_token(token)
    row = conn.execute(
        "SELECT s.*, u.name AS user_name, u.role AS role, u.active AS user_active, "
        "t.cell_id AS tablet_cell_id, t.active AS tablet_active "
        "FROM sessions s JOIN users u ON u.id = s.user_id "
        "LEFT JOIN tablets t ON t.id = s.tablet_id WHERE s.token_hash = ?",
        (token_hash,),
    ).fetchone()
    if row is None:
        return None
    now = int(time.time())
    if row["revoked_at"] is not None or row["expires_at"] <= now or not row["user_active"]:
        return None
    if row["tablet_id"] is not None and not row["tablet_active"]:
        return None
    return {
        "token_hash": row["token_hash"],
        "user_id": row["user_id"],
        "user_name": row["user_name"],
        "role": row["role"],
        "tablet_id": row["tablet_id"],
        "tablet_cell_id": row["tablet_cell_id"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
    }


def get_session(session: dict | None = Depends(optional_session)) -> dict:
    if session is None:
        raise DomainError("unauthenticated", "Please sign in to continue.", 401)
    return session


def require_tablet(session: dict = Depends(get_session)) -> dict:
    if not session.get("tablet_id"):
        raise DomainError(
            "tablet_session_required",
            "Sign in on a named shared tablet to capture or sync downtime claims.",
            403,
        )
    return session


def require_supervisor(session: dict = Depends(get_session)) -> dict:
    if session["role"] != "supervisor":
        raise DomainError("supervisor_required", "Only a supervisor can perform this action.", 403)
    return session


def require_supervisor_or_manager(session: dict = Depends(get_session)) -> dict:
    if session["role"] not in ("supervisor", "manager"):
        raise DomainError("forbidden", "Supervisor or manager access is required.", 403)
    return session


def session_public(session: dict | None) -> dict:
    if session is None:
        return {"authenticated": False}
    redirect = {"operator": "/tablet", "supervisor": "/supervisor", "manager": "/live"}[session["role"]]
    return {
        "authenticated": True,
        "user": {"id": session["user_id"], "name": session["user_name"], "role": session["role"]},
        "tablet": {"id": session["tablet_id"], "cell_id": session["tablet_cell_id"]} if session["tablet_id"] else None,
        "redirect": redirect,
    }
