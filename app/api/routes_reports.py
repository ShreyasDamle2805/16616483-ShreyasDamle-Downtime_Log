"""Current reports, signed comparison, integrity and Server-Sent Events."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ..db import connect
from ..domain.audit import current_change_seq, verify_integrity
from ..domain.meta import build_meta
from ..domain.reporting import build_shift_report
from ..domain.signoff import signed_context
from ..domain.timeutil import SHIFTS, shift_window
from ..errors import DomainError
from .deps import get_db, get_session

router = APIRouter(prefix="/api", tags=["reports"])


@router.get("/reports/shift")
def shift_report_route(
    date: str | None = Query(default=None),
    shift: str | None = Query(default=None),
    session: dict = Depends(get_session),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    if not (date and shift):
        meta = build_meta(conn, now)
        date, shift = meta["default_date"], meta["default_shift"]
    if shift not in SHIFTS:
        raise DomainError("invalid_shift", "Shift must be A, B or C.", 422)
    try:
        shift_window(date, shift)
    except ValueError as exc:
        raise DomainError("invalid_date", str(exc), 422) from exc
    report = build_shift_report(conn, date, shift, now=now)
    ctx = signed_context(conn, date, shift, report)
    return {
        "date": date,
        "shift": shift,
        "now": now,
        "report": report,
        "signed": ctx["signed"],
        "signoff": ctx["signoff"],
        "amendments": ctx["amendments"],
        "delta": ctx["delta"],
        "changed_since_signoff": ctx.get("changed_since_signoff", False),
        "integrity": verify_integrity(conn),
    }


async def event_stream(request: Request, initial_seq: int):
    """Yield an immediate refresh, then one refresh per committed change."""
    yield f"retry: 2000\nevent: refresh\ndata: {json.dumps({'seq': initial_seq})}\n\n"
    last_seq = initial_seq
    last_keepalive = time.monotonic()
    while True:
        if await request.is_disconnected():
            break
        await asyncio.sleep(0.5)
        conn = connect()
        try:
            seq = current_change_seq(conn)
        finally:
            conn.close()
        if seq != last_seq:
            last_seq = seq
            last_keepalive = time.monotonic()
            yield f"event: refresh\ndata: {json.dumps({'seq': seq})}\n\n"
        elif time.monotonic() - last_keepalive >= 15:
            last_keepalive = time.monotonic()
            yield ": keepalive\n\n"


@router.get("/events")
async def events_route(request: Request, session: dict = Depends(get_session)):
    conn = connect()
    try:
        seq = current_change_seq(conn)
    finally:
        conn.close()
    return StreamingResponse(
        event_stream(request, seq),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
