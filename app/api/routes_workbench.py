"""Supervisor workbench actions: resolve, split, merge, sign off and ingest."""

from __future__ import annotations

import json
import sqlite3
import time

from fastapi import APIRouter, Depends, Query

from ..db import transaction
from ..domain.audit import verify_integrity
from ..domain.ingest import ingest_stops
from ..domain.meta import build_meta
from ..domain.operations import execute_merge, execute_resolve, execute_split
from ..domain.reporting import build_shift_report
from ..domain.signoff import sign_off_shift, signed_context
from ..domain.structure import find_merge_candidates
from ..domain.taxonomy import taxonomy_for
from ..domain.timeutil import SHIFTS, parse_iso, parse_ist_datetime, shift_window
from ..errors import DomainError
from .deps import get_db, require_supervisor, require_supervisor_or_manager
from .models import IngestRequest, MergeRequest, ResolveRequest, SignoffRequest, SplitRequest

router = APIRouter(prefix="/api", tags=["workbench"])


def _check_shift(date: str, shift: str) -> None:
    if shift not in SHIFTS:
        raise DomainError("invalid_shift", "Shift must be A, B or C.", 422)
    try:
        shift_window(date, shift)
    except ValueError as exc:
        raise DomainError("invalid_date", str(exc), 422) from exc


@router.get("/workbench")
def get_workbench(
    date: str | None = Query(default=None),
    shift: str | None = Query(default=None),
    session: dict = Depends(require_supervisor_or_manager),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    if not (date and shift):
        meta = build_meta(conn, now)
        date, shift = meta["default_date"], meta["default_shift"]
    else:
        _check_shift(date, shift)
    report = build_shift_report(conn, date, shift, now=now)
    ctx = signed_context(conn, date, shift, report)
    return {
        "date": date,
        "shift": shift,
        "now": now,
        "shift_start_ts": report["shift_start_ts"],
        "shift_end_ts": report["shift_end_ts"],
        "report": report,
        "signed": ctx["signed"],
        "signoff": ctx["signoff"],
        "amendments": ctx["amendments"],
        "delta": ctx["delta"],
        "changed_since_signoff": ctx.get("changed_since_signoff", False),
        "integrity": verify_integrity(conn),
        "taxonomy": taxonomy_for(conn),
        "merge_candidates": find_merge_candidates(conn, report["shift_start_ts"], report["shift_end_ts"]),
        "can_act": session["role"] == "supervisor",
    }


@router.post("/segments/{segment_id}/resolve")
def resolve_segment_route(
    segment_id: str,
    body: ResolveRequest,
    session: dict = Depends(require_supervisor),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    direct = None
    claim_id = (body.claim_id or "").strip() or None
    if claim_id is None:
        if not body.reason_version or not body.reason_code:
            raise DomainError(
                "claim_required",
                "Choose a claim or provide a supervisor reason and sub-reason.",
                422,
            )
        direct = {
            "reason_version": body.reason_version,
            "reason_code": body.reason_code,
            "subreason_code": body.subreason_code,
            "comment": body.comment,
            "part_number": body.part_number,
        }
    with transaction(conn):
        result = execute_resolve(
            conn,
            segment_id=segment_id,
            actor_id=session["user_id"],
            now=now,
            claim_id=claim_id,
            direct=direct,
            reason=body.reason,
        )
    return {"ok": True, **result}


@router.post("/segments/{segment_id}/split")
def split_segment_route(
    segment_id: str,
    body: SplitRequest,
    session: dict = Depends(require_supervisor),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    at_ts = body.at_ts
    if at_ts is None:
        if not body.at_ist:
            raise DomainError("invalid_split", "Provide the split time as at_ts or at_ist.", 422)
        try:
            at_ts = parse_ist_datetime(body.at_ist)
        except ValueError as exc:
            raise DomainError("invalid_split", str(exc), 422) from exc
    with transaction(conn):
        result = execute_split(
            conn,
            segment_id=segment_id,
            at_ts=int(at_ts),
            actor_id=session["user_id"],
            now=now,
            reason=body.reason,
        )
    return {"ok": True, **result}


@router.post("/segments/merge")
def merge_segments_route(
    body: MergeRequest,
    session: dict = Depends(require_supervisor),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    with transaction(conn):
        result = execute_merge(
            conn,
            segment_ids=body.segment_ids,
            actor_id=session["user_id"],
            now=now,
            reason=body.reason,
        )
    return {"ok": True, **result}


@router.post("/shifts/signoff")
def signoff_route(
    body: SignoffRequest,
    session: dict = Depends(require_supervisor),
    conn: sqlite3.Connection = Depends(get_db),
):
    _check_shift(body.business_date, body.shift)
    now = int(time.time())
    with transaction(conn):
        result = sign_off_shift(
            conn,
            business_date=body.business_date,
            shift=body.shift,
            actor_id=session["user_id"],
            now=now,
        )
    return {"ok": True, **result}


@router.post("/ingest")
def ingest_route(
    body: IngestRequest,
    session: dict = Depends(require_supervisor_or_manager),
    conn: sqlite3.Connection = Depends(get_db),
):
    normalized = []
    for stop in body.stops:
        try:
            start_ts = parse_iso(stop.start)
            end_ts = parse_iso(stop.end) if stop.end is not None else None
        except (ValueError, TypeError) as exc:
            raise DomainError("invalid_stop", f"Stop {stop.stop_id} has an invalid timestamp", 422) from exc
        normalized.append(
            {
                "source_stop_id": stop.stop_id,
                "machine_id": stop.machine,
                "start_ts": start_ts,
                "end_ts": end_ts,
                "raw": stop.model_dump(),
            }
        )
    now = int(time.time())
    with transaction(conn):
        results = ingest_stops(conn, normalized, now=now, actor_id=session["user_id"])
    return {
        "ok": True,
        "ingested": sum(1 for r in results if r["status"] == "ingested"),
        "closed": sum(1 for r in results if r["status"] == "closed"),
        "unchanged": sum(1 for r in results if r["status"] == "unchanged"),
        "results": results,
    }


@router.get("/audit")
def audit_route(
    session: dict = Depends(require_supervisor_or_manager),
    conn: sqlite3.Connection = Depends(get_db),
):
    rows = conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    entries = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except ValueError:
            payload = {"raw": row["payload_json"]}
        entries.append(
            {
                "seq": row["seq"],
                "event_type": row["event_type"],
                "actor_id": row["actor_id"],
                "created_at": row["created_at"],
                "payload": payload,
                "prev_hash": row["prev_hash"],
                "entry_hash": row["entry_hash"],
            }
        )
    return {"integrity": verify_integrity(conn), "entries": entries}
