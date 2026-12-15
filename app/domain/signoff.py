"""Shift sign-off snapshots and append-only post-sign-off amendments."""

from __future__ import annotations

import json
import sqlite3
import uuid

from ..errors import DomainError
from .audit import append_audit, bump_change, canonical_json, sha256_hex
from .reporting import build_shift_report, report_summary
from .timeutil import shift_window


def get_signoff(conn: sqlite3.Connection, business_date: str, shift: str):
    return conn.execute(
        "SELECT * FROM signoffs WHERE plant_id = 'UNIT2' AND business_date = ? AND shift = ?",
        (business_date, shift),
    ).fetchone()


def sign_off_shift(
    conn: sqlite3.Connection, *, business_date: str, shift: str, actor_id: str, now: int
) -> dict:
    """Freeze the current shift state. Unresolved states are warnings, never blockers."""
    actor = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (actor_id,)).fetchone()
    if actor is None or actor["role"] != "supervisor":
        raise DomainError("supervisor_required", "Only a supervisor can sign off a shift", 403)
    ws, we = shift_window(business_date, shift)
    if now < we:
        raise DomainError("shift_not_ended", "This shift has not ended yet", 409)
    if get_signoff(conn, business_date, shift) is not None:
        raise DomainError("already_signed", "This shift has already been signed off", 409)

    report = build_shift_report(conn, business_date, shift, now=now)
    baseline = {
        **report,
        "snapshot": {
            "signed_at": now,
            "cutoff_ts": we,
            "signed_by": actor_id,
            "business_date": business_date,
            "shift": shift,
        },
    }
    baseline_json = canonical_json(baseline)
    baseline_hash = sha256_hex(baseline_json)
    signoff_id = str(uuid.uuid4())
    audit_seq = append_audit(
        conn,
        "shift_signed_off",
        {
            "signoff_id": signoff_id,
            "business_date": business_date,
            "shift": shift,
            "signed_by": actor_id,
            "signed_at": now,
            "cutoff_ts": we,
            "baseline_hash": baseline_hash,
        },
        actor_id,
        now,
    )
    conn.execute(
        "INSERT INTO signoffs(id, plant_id, business_date, shift, shift_start_ts, shift_end_ts, "
        "cutoff_ts, signed_by, signed_at, baseline_json, baseline_hash, audit_seq) "
        "VALUES (?, 'UNIT2', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            signoff_id,
            business_date,
            shift,
            ws,
            we,
            we,
            actor_id,
            now,
            baseline_json,
            baseline_hash,
            audit_seq,
        ),
    )
    bump_change(conn)
    return {
        "id": signoff_id,
        "business_date": business_date,
        "shift": shift,
        "signed_by": actor_id,
        "signed_by_name": actor["name"],
        "signed_at": now,
        "cutoff_ts": we,
        "baseline_hash": baseline_hash,
        "audit_seq": audit_seq,
        "baseline": baseline,
    }


def append_amendment(
    conn: sqlite3.Connection,
    *,
    signoff,
    actor_id: str | None,
    kind: str,
    detail: dict,
    before_summary: dict,
    after_summary: dict,
    reason: str,
    now: int,
) -> dict:
    reason = (reason or "").strip()
    if not reason:
        raise DomainError(
            "reason_required",
            "A reason is required because this change affects a signed-off shift.",
            422,
        )
    seq_row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM amendments WHERE signoff_id = ?",
        (signoff["id"],),
    ).fetchone()
    seq = int(seq_row["max_seq"]) + 1
    amendment_id = str(uuid.uuid4())
    before_json = canonical_json(before_summary)
    after_json = canonical_json(after_summary)
    detail_json = canonical_json(detail)
    before_hash = sha256_hex(before_json)
    after_hash = sha256_hex(after_json)
    amendment_hash = sha256_hex(
        canonical_json(
            {
                "id": amendment_id,
                "signoff_id": signoff["id"],
                "seq": seq,
                "actor_id": actor_id,
                "created_at": now,
                "reason": reason,
                "kind": kind,
                "detail_json": detail_json,
                "before_json": before_json,
                "after_json": after_json,
            }
        )
    )
    audit_seq = append_audit(
        conn,
        "amendment",
        {
            "amendment_id": amendment_id,
            "signoff_id": signoff["id"],
            "business_date": signoff["business_date"],
            "shift": signoff["shift"],
            "seq": seq,
            "actor_id": actor_id,
            "created_at": now,
            "kind": kind,
            "reason": reason,
            "detail": detail,
            "before_hash": before_hash,
            "after_hash": after_hash,
            "amendment_hash": amendment_hash,
        },
        actor_id,
        now,
    )
    conn.execute(
        "INSERT INTO amendments(id, signoff_id, seq, actor_id, created_at, reason, kind, detail_json, "
        "before_json, after_json, audit_seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            amendment_id,
            signoff["id"],
            seq,
            actor_id,
            now,
            reason,
            kind,
            detail_json,
            before_json,
            after_json,
            audit_seq,
        ),
    )
    bump_change(conn)
    return {
        "id": amendment_id,
        "signoff_id": signoff["id"],
        "seq": seq,
        "actor_id": actor_id,
        "created_at": now,
        "reason": reason,
        "kind": kind,
        "detail": detail,
        "before": before_summary,
        "after": after_summary,
        "before_hash": before_hash,
        "after_hash": after_hash,
        "amendment_hash": amendment_hash,
        "audit_seq": audit_seq,
    }


def list_amendments(conn: sqlite3.Connection, signoff_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT a.*, u.name AS actor_name FROM amendments a "
        "LEFT JOIN users u ON u.id = a.actor_id "
        "WHERE a.signoff_id = ? ORDER BY a.seq",
        (signoff_id,),
    ).fetchall()
    result: list[dict] = []
    for row in rows:
        result.append(
            {
                "id": row["id"],
                "signoff_id": row["signoff_id"],
                "seq": row["seq"],
                "actor_id": row["actor_id"],
                "actor_name": row["actor_name"] or "Machine feed",
                "created_at": row["created_at"],
                "reason": row["reason"],
                "kind": row["kind"],
                "detail": json.loads(row["detail_json"]),
                "before": json.loads(row["before_json"]),
                "after": json.loads(row["after_json"]),
                "before_hash": sha256_hex(row["before_json"]),
                "after_hash": sha256_hex(row["after_json"]),
                "amendment_hash": sha256_hex(
                    canonical_json(
                        {
                            "id": row["id"],
                            "signoff_id": row["signoff_id"],
                            "seq": row["seq"],
                            "actor_id": row["actor_id"],
                            "created_at": row["created_at"],
                            "reason": row["reason"],
                            "kind": row["kind"],
                            "detail_json": row["detail_json"],
                            "before_json": row["before_json"],
                            "after_json": row["after_json"],
                        }
                    )
                ),
                "audit_seq": row["audit_seq"],
            }
        )
    return result


def signed_context(
    conn: sqlite3.Connection, business_date: str, shift: str, current_report: dict
) -> dict:
    """Signed baseline, amendments and the difference from the current report."""
    signoff = get_signoff(conn, business_date, shift)
    if signoff is None:
        return {"signed": False, "signoff": None, "amendments": [], "delta": None}
    baseline = json.loads(signoff["baseline_json"])
    signer = conn.execute("SELECT name FROM users WHERE id = ?", (signoff["signed_by"],)).fetchone()
    before = report_summary(baseline)
    after = report_summary(current_report)
    seconds_fields = (
        "total_seconds",
        "tagged_seconds",
        "provisional_seconds",
        "disputed_seconds",
        "untagged_seconds",
    )
    delta = {field: after[field] - before[field] for field in seconds_fields}
    if before["tagged_pct"] is not None and after["tagged_pct"] is not None:
        delta["tagged_pct"] = round(after["tagged_pct"] - before["tagged_pct"], 2)
    else:
        delta["tagged_pct"] = None
    return {
        "signed": True,
        "signoff": {
            "id": signoff["id"],
            "business_date": signoff["business_date"],
            "shift": signoff["shift"],
            "signed_by": signoff["signed_by"],
            "signed_by_name": signer["name"] if signer else signoff["signed_by"],
            "signed_at": signoff["signed_at"],
            "cutoff_ts": signoff["cutoff_ts"],
            "baseline_hash": signoff["baseline_hash"],
            "audit_seq": signoff["audit_seq"],
            "baseline": baseline,
        },
        "amendments": list_amendments(conn, signoff["id"]),
        "delta": delta,
        "changed_since_signoff": canonical_json(report_summary(baseline)) != canonical_json(after),
    }
