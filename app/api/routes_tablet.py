"""Shared-tablet state, online claims, withdrawal and idempotent offline sync."""

from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError

from ..db import transaction
from ..domain.claims import create_operator_claim, withdraw_operator_claim
from ..domain.meta import build_meta
from ..domain.reporting import build_shift_report
from ..domain.signoff import get_signoff
from ..domain.taxonomy import taxonomy_for
from ..domain.timeutil import SHIFTS, shift_window
from ..errors import DomainError
from .deps import get_db, get_session, require_tablet
from .models import ClaimCreate, SyncRequest, WithdrawRequest

router = APIRouter(prefix="/api", tags=["tablet"])


def _validate_shift(date: str, shift: str) -> None:
    if shift not in SHIFTS:
        raise DomainError("invalid_shift", "Shift must be A, B or C.", 422)
    try:
        shift_window(date, shift)
    except ValueError as exc:
        raise DomainError("invalid_date", str(exc), 422) from exc


@router.get("/tablet/state")
def tablet_state(
    date: str | None = Query(default=None),
    shift: str | None = Query(default=None),
    session: dict = Depends(require_tablet),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    tablet_id = session["tablet_id"]
    tablet = conn.execute(
        "SELECT t.*, c.name AS cell_name FROM tablets t JOIN cells c ON c.id = t.cell_id WHERE t.id = ?",
        (tablet_id,),
    ).fetchone()
    if tablet is None:
        raise DomainError("unknown_tablet", "Tablet not found", 404)
    cell_id = tablet["cell_id"]
    defaulted = not (date and shift)
    if defaulted:
        meta = build_meta(conn, now, cell_id)
        date, shift = meta["default_date"], meta["default_shift"]
    else:
        _validate_shift(date, shift)

    report = build_shift_report(conn, date, shift, now=now, cell_id=cell_id)
    machines = [
        dict(row)
        for row in conn.execute(
            "SELECT id, name, cell_id FROM machines WHERE cell_id = ? ORDER BY name", (cell_id,)
        ).fetchall()
    ]
    operators = [
        dict(row)
        for row in conn.execute(
            "SELECT id, name FROM users WHERE role = 'operator' AND active = 1 ORDER BY name"
        ).fetchall()
    ]
    meta = build_meta(conn, now, cell_id)
    signed = get_signoff(conn, date, shift) is not None
    return {
        "tablet": {"id": tablet["id"], "label": tablet["label"], "cell_id": cell_id, "cell_name": tablet["cell_name"]},
        "cell": {"id": cell_id, "name": tablet["cell_name"]},
        "date": date,
        "shift": shift,
        "defaulted": defaulted,
        "dates": meta["dates"],
        "selections": meta["selections"],
        "shifts": meta["shifts"],
        "current_date": meta["current_date"],
        "current_shift": meta["current_shift"],
        "shift_start_ts": report["shift_start_ts"],
        "shift_end_ts": report["shift_end_ts"],
        "server_now": now,
        "signed": signed,
        "operators": operators,
        "machines": machines,
        "taxonomy": taxonomy_for(conn),
        "report": report,
    }


@router.post("/claims")
def create_claim(
    body: ClaimCreate,
    session: dict = Depends(require_tablet),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    with transaction(conn):
        result = create_operator_claim(
            conn,
            tablet_id=session["tablet_id"],
            data=body.model_dump(),
            now=now,
        )
    return {
        "ok": True,
        "duplicate": result["duplicate"],
        "claim": result["claim"],
        "segment_ids": result["segment_ids"],
    }


@router.post("/claims/{claim_id}/withdraw")
def withdraw_claim(
    claim_id: str,
    body: WithdrawRequest,
    session: dict = Depends(require_tablet),
    conn: sqlite3.Connection = Depends(get_db),
):
    now = int(time.time())
    with transaction(conn):
        result = withdraw_operator_claim(
            conn,
            claim_id=claim_id,
            operator_id=body.operator_id,
            tablet_id=session["tablet_id"],
            now=now,
        )
    return {"ok": True, **result}


@router.post("/sync")
def sync_claims(
    body: SyncRequest,
    session: dict = Depends(require_tablet),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Apply queued offline events independently and idempotently.

    A rejected event does not roll back its neighbours. The client must retain
    each event whose result has ok=false.
    """
    results: list[dict] = []
    for index, event in enumerate(body.events):
        event_id = event.get("id") if isinstance(event, dict) else None
        try:
            payload = ClaimCreate.model_validate(event).model_dump()
            now = int(time.time())
            with transaction(conn):
                outcome = create_operator_claim(
                    conn,
                    tablet_id=session["tablet_id"],
                    data=payload,
                    now=now,
                )
            results.append(
                {
                    "index": index,
                    "id": payload["id"],
                    "ok": True,
                    "duplicate": outcome["duplicate"],
                    "claim": outcome["claim"],
                    "segment_ids": outcome["segment_ids"],
                }
            )
        except ValidationError as exc:
            results.append(
                {
                    "index": index,
                    "id": event_id,
                    "ok": False,
                    "status": 422,
                    "code": "invalid_event",
                    "error": "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()),
                }
            )
        except DomainError as exc:
            results.append(
                {
                    "index": index,
                    "id": event_id,
                    "ok": False,
                    "status": exc.status,
                    "code": exc.code,
                    "error": exc.message,
                    "details": exc.details,
                }
            )
    return {
        "ok": True,
        "accepted": sum(1 for r in results if r["ok"]),
        "rejected": sum(1 for r in results if not r["ok"]),
        "results": results,
    }
