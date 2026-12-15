"""Claims, claim-to-segment links and the four derived attribution states."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid

from ..errors import DomainError
from .audit import append_audit, bump_change, canonical_json
from .taxonomy import check_completeness, get_reason, labels_for
from .timeutil import ranges_overlap

CLAIM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


def _normalise_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _normalise_pn(value: str | None) -> str | None:
    value = _normalise_text(value)
    return value.upper() if value else None


def claim_answer(row) -> tuple:
    """Two claims agree only when their whole attribution content agrees."""
    return (
        row["reason_version"],
        row["reason_code"],
        row["subreason_code"] or "",
        (row["comment"] or "").strip(),
        (row["part_number"] or "").strip().upper(),
    )


def serialize_claim(conn: sqlite3.Connection, row) -> dict:
    complete, issues, known = check_completeness(
        conn,
        row["reason_version"],
        row["reason_code"],
        row["subreason_code"],
        row["comment"],
        row["part_number"],
    )
    reason_label, subreason_label = labels_for(
        conn, row["reason_version"], row["reason_code"], row["subreason_code"]
    )
    author = conn.execute("SELECT name, role FROM users WHERE id = ?", (row["author_id"],)).fetchone()
    try:
        source_ids = json.loads(row["source_stop_ids"] or "[]")
    except ValueError:
        source_ids = []
    return {
        "id": row["id"],
        "author_id": row["author_id"],
        "author_name": author["name"] if author else row["author_id"],
        "author_role": row["author_role"],
        "reason_version": row["reason_version"],
        "reason_code": row["reason_code"],
        "reason_label": reason_label,
        "subreason_code": row["subreason_code"],
        "subreason_label": subreason_label,
        "comment": row["comment"],
        "part_number": row["part_number"],
        "start_ts": row["start_ts"],
        "end_ts": row["end_ts"],
        "source_stop_ids": source_ids,
        "tablet_id": row["tablet_id"],
        "capture_mode": row["capture_mode"],
        "captured_at": row["captured_at"],
        "received_at": row["received_at"],
        "status": row["status"],
        "complete": bool(complete and known),
        "known_taxonomy": bool(known),
        "issues": issues,
    }


def active_claims_for_segment(conn: sqlite3.Connection, segment_id: str):
    return conn.execute(
        "SELECT c.*, u.name AS author_name FROM segment_claims sc "
        "JOIN claims c ON c.id = sc.claim_id "
        "JOIN users u ON u.id = c.author_id "
        "WHERE sc.segment_id = ? AND sc.link_status = 'active' AND c.status = 'active' "
        "ORDER BY c.received_at, c.id",
        (segment_id,),
    ).fetchall()


def segment_state(conn: sqlite3.Connection, segment) -> dict:
    """Derive tagged/provisional/disputed/untagged from active claims and acceptance."""
    rows = active_claims_for_segment(conn, segment["id"])
    claims = [serialize_claim(conn, row) for row in rows]
    answers = {claim_answer(row) for row in rows}
    accepted_id = segment["accepted_claim_id"]
    accepted_active = any(c["id"] == accepted_id for c in claims)

    if not rows:
        state = "untagged"
        accepted_claim_id = None
        representative = None
    elif len(answers) > 1:
        state = "disputed"
        accepted_claim_id = None
        representative = None
    elif accepted_active:
        state = "tagged"
        accepted_claim_id = accepted_id
        representative = accepted_id
    else:
        state = "provisional"
        accepted_claim_id = None
        representative = claims[0]["id"]

    for claim in claims:
        claim["is_accepted"] = bool(state == "tagged" and claim["id"] == accepted_claim_id)

    accepted_claim = next((c for c in claims if c["id"] == accepted_claim_id), None)
    return {
        "state": state,
        "claims": claims,
        "accepted_claim_id": accepted_claim_id,
        "accepted_claim": accepted_claim,
        "representative_claim_id": representative,
    }


def current_segments_for_machine(conn: sqlite3.Connection, machine_id: str):
    return conn.execute(
        "SELECT * FROM segments WHERE machine_id = ? ORDER BY start_ts, id", (machine_id,)
    ).fetchall()


def overlapping_segments(conn: sqlite3.Connection, machine_id: str, start_ts: int, end_ts: int | None):
    rows = current_segments_for_machine(conn, machine_id)
    return [r for r in rows if ranges_overlap(r["start_ts"], r["end_ts"], start_ts, end_ts)]


def signed_signoffs_for_range(
    conn: sqlite3.Connection, start_ts: int, end_ts: int | None, now: int
):
    """Signed shifts overlapping an interval; open ends are treated as continuing to now."""
    end_effective = end_ts if end_ts is not None else max(now, start_ts + 1)
    return conn.execute(
        "SELECT * FROM signoffs WHERE shift_start_ts < ? AND shift_end_ts > ? "
        "ORDER BY shift_start_ts, shift",
        (end_effective, start_ts),
    ).fetchall()


def _row_payload(conn, claim_id: str) -> dict:
    row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    return serialize_claim(conn, row)


def _insert_claim(conn: sqlite3.Connection, values: dict) -> sqlite3.Row:
    conn.execute(
        "INSERT INTO claims(id, plant_id, machine_id, author_id, author_role, reason_version, "
        "reason_code, subreason_code, comment, part_number, start_ts, end_ts, source_stop_ids, "
        "tablet_id, capture_mode, captured_at, received_at, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')",
        (
            values["id"],
            values["plant_id"],
            values["machine_id"],
            values["author_id"],
            values["author_role"],
            values["reason_version"],
            values["reason_code"],
            values.get("subreason_code"),
            values.get("comment"),
            values.get("part_number"),
            values["start_ts"],
            values["end_ts"],
            canonical_json(values.get("source_stop_ids", [])),
            values.get("tablet_id"),
            values["capture_mode"],
            values["captured_at"],
            values["received_at"],
        ),
    )
    return conn.execute("SELECT * FROM claims WHERE id = ?", (values["id"],)).fetchone()


def _link_claim(conn: sqlite3.Connection, claim_id: str, segments, now: int) -> list[str]:
    segment_ids: list[str] = []
    for seg in segments:
        conn.execute(
            "INSERT OR IGNORE INTO segment_claims(segment_id, claim_id, link_status, linked_at) "
            "VALUES (?, ?, 'active', ?)",
            (seg["id"], claim_id, now),
        )
        segment_ids.append(seg["id"])
    return segment_ids


def _same_claim_payload(existing, values: dict) -> bool:
    try:
        existing_sources = json.loads(existing["source_stop_ids"] or "[]")
    except ValueError:
        existing_sources = []
    return (
        existing["plant_id"] == values["plant_id"]
        and existing["machine_id"] == values["machine_id"]
        and existing["author_id"] == values["author_id"]
        and existing["reason_version"] == values["reason_version"]
        and existing["reason_code"] == values["reason_code"]
        and (existing["subreason_code"] or None) == (values.get("subreason_code") or None)
        and (existing["comment"] or None) == (values.get("comment") or None)
        and (existing["part_number"] or None) == (values.get("part_number") or None)
        and existing["start_ts"] == values["start_ts"]
        and existing["end_ts"] == values["end_ts"]
        and existing_sources == values.get("source_stop_ids", [])
        and (existing["tablet_id"] or None) == (values.get("tablet_id") or None)
        and existing["capture_mode"] == values["capture_mode"]
        and existing["captured_at"] == values["captured_at"]
    )


def create_operator_claim(
    conn: sqlite3.Connection,
    *,
    tablet_id: str,
    data: dict,
    now: int,
) -> dict:
    """Create or idempotently return an offline/online operator claim."""
    claim_id = str(data.get("id") or "").strip()
    if not CLAIM_ID_RE.fullmatch(claim_id):
        raise DomainError("invalid_claim_id", "Claim ID must be a client-generated identifier", 422)

    tablet = conn.execute("SELECT * FROM tablets WHERE id = ? AND active = 1", (tablet_id,)).fetchone()
    if tablet is None:
        raise DomainError("tablet_inactive", "This tablet is not active", 403)
    plant_id = tablet["plant_id"]

    machine = conn.execute("SELECT * FROM machines WHERE id = ?", (data.get("machine_id") or "",)).fetchone()
    if machine is None or machine["plant_id"] != plant_id:
        raise DomainError("unknown_machine", "Unknown machine", 404)
    if machine["cell_id"] != tablet["cell_id"]:
        raise DomainError("wrong_cell", "This tablet can only tag stops in its assigned cell", 403)

    operator_id = str(data.get("operator_id") or "").strip()
    operator = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (operator_id,)).fetchone()
    if operator is None or operator["role"] != "operator":
        raise DomainError("invalid_operator", "Choose an active operator", 422)

    try:
        start_ts = int(data.get("start_ts"))
        raw_end = data.get("end_ts")
        end_ts = None if raw_end is None else int(raw_end)
        captured_at = int(data.get("captured_at")) if data.get("captured_at") is not None else now
    except (TypeError, ValueError) as exc:
        raise DomainError("invalid_interval", "Start, end and capture time must be epoch seconds", 422) from exc
    if end_ts is not None and end_ts <= start_ts:
        raise DomainError("invalid_interval", "Stop end must be after its start", 422)
    if start_ts <= 0:
        raise DomainError("invalid_interval", "Stop start is invalid", 422)

    version = str(data.get("reason_version") or "").strip()
    reason_code = str(data.get("reason_code") or "").strip()
    if not version or not reason_code:
        raise DomainError("invalid_reason", "Choose a reason before saving the claim.", 422)
    subreason_code = _normalise_text(data.get("subreason_code"))
    comment = _normalise_text(data.get("comment"))
    part_number = _normalise_pn(data.get("part_number"))
    capture_mode = data.get("capture_mode") or "online"
    if capture_mode not in ("online", "offline"):
        raise DomainError("invalid_capture_mode", "Capture mode must be online or offline", 422)
    raw_sources = data.get("source_stop_ids") or []
    if not isinstance(raw_sources, list) or not all(isinstance(x, str) for x in raw_sources):
        raise DomainError("invalid_sources", "Source stop IDs must be a list of strings", 422)

    reason = get_reason(conn, version, reason_code)
    if reason is not None and reason["supervisor_only"]:
        raise DomainError(
            "supervisor_only",
            "This reason can only be recorded by a supervisor",
            403,
        )

    values = {
        "id": claim_id,
        "plant_id": plant_id,
        "machine_id": machine["id"],
        "author_id": operator["id"],
        "author_role": operator["role"],
        "reason_version": version,
        "reason_code": reason_code,
        "subreason_code": subreason_code,
        "comment": comment,
        "part_number": part_number,
        "start_ts": start_ts,
        "end_ts": end_ts,
        "source_stop_ids": raw_sources,
        "tablet_id": tablet_id,
        "capture_mode": capture_mode,
        "captured_at": captured_at,
        "received_at": now,
    }

    existing = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if existing is not None:
        if not _same_claim_payload(existing, values):
            raise DomainError(
                "claim_id_conflict",
                "This claim ID was already used with different content",
                409,
            )
        linked = [
            r["segment_id"]
            for r in conn.execute(
                "SELECT segment_id FROM segment_claims WHERE claim_id = ? ORDER BY segment_id",
                (claim_id,),
            ).fetchall()
        ]
        return {"claim": serialize_claim(conn, existing), "segment_ids": linked, "duplicate": True}

    matching = overlapping_segments(conn, machine["id"], start_ts, end_ts)
    if not matching:
        raise DomainError(
            "no_matching_downtime",
            "The stop no longer exists. Refresh the tablet and try again.",
            409,
        )

    for seg in matching:
        signed = signed_signoffs_for_range(
            conn, seg["start_ts"], seg["end_ts"], now
        )
        if signed:
            raise DomainError(
                "signed_shift",
                "This stop belongs to a signed-off shift. A supervisor must record the change as an amendment.",
                409,
            )

    row = _insert_claim(conn, values)
    segment_ids = _link_claim(conn, claim_id, matching, now)
    append_audit(
        conn,
        "claim_captured",
        {
            "claim_id": claim_id,
            "author_id": operator["id"],
            "machine_id": machine["id"],
            "start_ts": start_ts,
            "end_ts": end_ts,
            "reason_version": version,
            "reason_code": reason_code,
            "subreason_code": subreason_code,
            "capture_mode": capture_mode,
            "captured_at": captured_at,
            "received_at": now,
            "tablet_id": tablet_id,
        },
        operator["id"],
        now,
    )
    bump_change(conn)
    return {"claim": serialize_claim(conn, row), "segment_ids": segment_ids, "duplicate": False}


def withdraw_operator_claim(
    conn: sqlite3.Connection, *, claim_id: str, operator_id: str, tablet_id: str, now: int
) -> dict:
    claim = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if claim is None:
        raise DomainError("claim_not_found", "Claim not found", 404)
    if claim["author_id"] != operator_id:
        raise DomainError("not_your_claim", "Only the operator named on the claim can withdraw it", 403)
    if claim["tablet_id"] != tablet_id:
        raise DomainError("wrong_tablet", "This claim belongs to another tablet", 403)
    if claim["status"] == "withdrawn":
        return {"claim": serialize_claim(conn, claim), "duplicate": True}
    if claim["status"] != "active":
        raise DomainError("claim_not_active", "This claim is no longer active", 409)
    for seg in conn.execute(
        "SELECT s.* FROM segment_claims sc JOIN segments s ON s.id = sc.segment_id "
        "WHERE sc.claim_id = ? AND sc.link_status = 'active'",
        (claim_id,),
    ).fetchall():
        if signed_signoffs_for_range(conn, seg["start_ts"], seg["end_ts"], now):
            raise DomainError(
                "signed_shift",
                "This stop belongs to a signed-off shift. A supervisor must record the change as an amendment.",
                409,
            )
    conn.execute(
        "UPDATE claims SET status = 'withdrawn', status_changed_at = ? WHERE id = ?",
        (now, claim_id),
    )
    append_audit(
        conn,
        "claim_withdrawn",
        {"claim_id": claim_id, "operator_id": operator_id, "tablet_id": tablet_id, "withdrawn_at": now},
        operator_id,
        now,
    )
    bump_change(conn)
    row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    return {"claim": serialize_claim(conn, row), "duplicate": False}


def resolve_segment(
    conn: sqlite3.Connection,
    *,
    segment_id: str,
    actor_id: str,
    claim_id: str | None = None,
    direct: dict | None = None,
    now: int,
):
    """Accept an existing claim or create and accept a supervisor's direct claim."""
    segment = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    if segment is None:
        raise DomainError("segment_not_found", "Downtime segment not found", 404)
    actor = conn.execute("SELECT * FROM users WHERE id = ?", (actor_id,)).fetchone()
    if actor is None or actor["role"] != "supervisor":
        raise DomainError("supervisor_required", "Only a supervisor can resolve downtime", 403)

    if claim_id:
        chosen = conn.execute(
            "SELECT c.* FROM segment_claims sc JOIN claims c ON c.id = sc.claim_id "
            "WHERE sc.segment_id = ? AND sc.claim_id = ? AND sc.link_status = 'active' "
            "AND c.status = 'active'",
            (segment_id, claim_id),
        ).fetchone()
        if chosen is None:
            raise DomainError(
                "claim_not_linked", "That claim is not active on this segment", 422
            )
        complete, issues, known = check_completeness(
            conn,
            chosen["reason_version"],
            chosen["reason_code"],
            chosen["subreason_code"],
            chosen["comment"],
            chosen["part_number"],
        )
        if not (complete and known):
            raise DomainError(
                "incomplete_claim",
                "This claim cannot be accepted yet: " + "; ".join(issues),
                422,
                details={"issues": issues},
            )
        accepted_id = chosen["id"]
    elif direct is not None:
        version = str(direct.get("reason_version") or "").strip()
        reason_code = str(direct.get("reason_code") or "").strip()
        subreason_code = _normalise_text(direct.get("subreason_code"))
        comment = _normalise_text(direct.get("comment"))
        part_number = _normalise_pn(direct.get("part_number"))
        complete, issues, known = check_completeness(
            conn, version, reason_code, subreason_code, comment, part_number
        )
        if not (complete and known):
            raise DomainError(
                "incomplete_claim",
                "The supervisor attribution is incomplete: " + "; ".join(issues),
                422,
                details={"issues": issues},
            )
        new_id = str(uuid.uuid4())
        row = _insert_claim(
            conn,
            {
                "id": new_id,
                "plant_id": segment["plant_id"],
                "machine_id": segment["machine_id"],
                "author_id": actor_id,
                "author_role": "supervisor",
                "reason_version": version,
                "reason_code": reason_code,
                "subreason_code": subreason_code,
                "comment": comment,
                "part_number": part_number,
                "start_ts": segment["start_ts"],
                "end_ts": segment["end_ts"],
                "source_stop_ids": json.loads(segment["source_stop_ids"] or "[]"),
                "tablet_id": None,
                "capture_mode": "supervisor",
                "captured_at": now,
                "received_at": now,
            },
        )
        _link_claim(conn, new_id, [segment], now)
        accepted_id = new_id
    else:
        raise DomainError("claim_required", "Choose a claim or provide a supervisor attribution", 422)

    accepted_row = conn.execute("SELECT * FROM claims WHERE id = ?", (accepted_id,)).fetchone()
    accepted_answer = claim_answer(accepted_row)
    other_links = conn.execute(
        "SELECT c.* FROM segment_claims sc JOIN claims c ON c.id = sc.claim_id "
        "WHERE sc.segment_id = ? AND sc.claim_id <> ? AND sc.link_status = 'active' "
        "AND c.status = 'active'",
        (segment_id, accepted_id),
    ).fetchall()
    for other in other_links:
        # Equivalent claims are not a dispute: keep their authors visible.
        if claim_answer(other) != accepted_answer:
            conn.execute(
                "UPDATE segment_claims SET link_status = 'dismissed', dismissed_by = ?, dismissed_at = ? "
                "WHERE segment_id = ? AND claim_id = ?",
                (actor_id, now, segment_id, other["id"]),
            )
    conn.execute(
        "UPDATE segments SET accepted_claim_id = ?, accepted_by = ?, accepted_at = ?, "
        "revision = revision + 1, updated_at = ? WHERE id = ?",
        (accepted_id, actor_id, now, now, segment_id),
    )
    updated = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    state = segment_state(conn, updated)
    return {
        "segment_id": segment_id,
        "accepted_claim_id": accepted_id,
        "state": state["state"],
        "claim": _row_payload(conn, accepted_id),
    }
