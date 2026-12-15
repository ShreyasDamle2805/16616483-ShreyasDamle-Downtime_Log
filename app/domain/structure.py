"""Supervisor structural edits: splitting and merging downtime segments."""

from __future__ import annotations

import json
import sqlite3
import uuid

from ..errors import DomainError
from .audit import canonical_json
from .timeutil import ranges_overlap


def _active_claim_ids(conn: sqlite3.Connection, segment_ids: list[str]) -> list[str]:
    if not segment_ids:
        return []
    marks = ",".join("?" for _ in segment_ids)
    rows = conn.execute(
        f"SELECT DISTINCT sc.claim_id FROM segment_claims sc "
        f"JOIN claims c ON c.id = sc.claim_id "
        f"WHERE sc.segment_id IN ({marks}) AND sc.link_status = 'active' AND c.status = 'active' "
        f"ORDER BY sc.claim_id",
        tuple(segment_ids),
    ).fetchall()
    return [r["claim_id"] for r in rows]


def _insert_segment(
    conn: sqlite3.Connection,
    *,
    plant_id: str,
    machine_id: str,
    start_ts: int,
    end_ts: int | None,
    source_stop_ids: list[str],
    now: int,
) -> str:
    segment_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO segments(id, plant_id, machine_id, start_ts, end_ts, source_stop_ids, "
        "created_at, updated_at, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (segment_id, plant_id, machine_id, start_ts, end_ts, canonical_json(source_stop_ids), now, now),
    )
    return segment_id


def _link_claims_to_segment(conn: sqlite3.Connection, segment_id: str, claim_ids: list[str], now: int) -> None:
    segment = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    for claim_id in claim_ids:
        claim = conn.execute("SELECT * FROM claims WHERE id = ? AND status = 'active'", (claim_id,)).fetchone()
        if claim is None:
            continue
        if ranges_overlap(claim["start_ts"], claim["end_ts"], segment["start_ts"], segment["end_ts"]):
            conn.execute(
                "INSERT OR IGNORE INTO segment_claims(segment_id, claim_id, link_status, linked_at) "
                "VALUES (?, ?, 'active', ?)",
                (segment_id, claim_id, now),
            )


def split_segment(
    conn: sqlite3.Connection, *, segment_id: str, at_ts: int, actor_id: str, now: int, reason: str | None = None
) -> dict:
    segment = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    if segment is None:
        raise DomainError("segment_not_found", "Downtime segment not found", 404)
    try:
        at_ts = int(at_ts)
    except (TypeError, ValueError) as exc:
        raise DomainError("invalid_split", "Split time must be epoch seconds", 422) from exc
    upper = segment["end_ts"] if segment["end_ts"] is not None else now
    if not (segment["start_ts"] < at_ts < upper):
        raise DomainError(
            "invalid_split",
            "Split time must be strictly inside the segment (and before now for an open stop)",
            422,
        )

    claim_ids = _active_claim_ids(conn, [segment_id])
    sources = json.loads(segment["source_stop_ids"] or "[]")
    conn.execute("DELETE FROM segments WHERE id = ?", (segment_id,))
    left_id = _insert_segment(
        conn,
        plant_id=segment["plant_id"],
        machine_id=segment["machine_id"],
        start_ts=segment["start_ts"],
        end_ts=at_ts,
        source_stop_ids=sources,
        now=now,
    )
    right_id = _insert_segment(
        conn,
        plant_id=segment["plant_id"],
        machine_id=segment["machine_id"],
        start_ts=at_ts,
        end_ts=segment["end_ts"],
        source_stop_ids=sources,
        now=now,
    )
    _link_claims_to_segment(conn, left_id, claim_ids, now)
    _link_claims_to_segment(conn, right_id, claim_ids, now)

    op_id = str(uuid.uuid4())
    detail = {
        "op_id": op_id,
        "parent": {
            "id": segment["id"],
            "start_ts": segment["start_ts"],
            "end_ts": segment["end_ts"],
            "accepted_claim_id": segment["accepted_claim_id"],
            "source_stop_ids": sources,
        },
        "at_ts": at_ts,
        "children": [left_id, right_id],
        "carried_claim_ids": claim_ids,
        "actor_id": actor_id,
        "reason": reason,
        "at": now,
    }
    conn.execute(
        "INSERT INTO structural_ops(id, plant_id, machine_id, op_type, actor_id, created_at, reason, detail_json) "
        "VALUES (?, ?, ?, 'split', ?, ?, ?, ?)",
        (op_id, segment["plant_id"], segment["machine_id"], actor_id, now, reason, canonical_json(detail)),
    )
    return {"op_id": op_id, "segment_ids": [left_id, right_id], "detail": detail}


def merge_segments(
    conn: sqlite3.Connection, *, segment_ids: list[str], actor_id: str, now: int, reason: str | None = None
) -> dict:
    if not isinstance(segment_ids, list) or len(segment_ids) != 2 or segment_ids[0] == segment_ids[1]:
        raise DomainError("invalid_merge", "Choose two distinct segments to merge", 422)
    first = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_ids[0],)).fetchone()
    second = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_ids[1],)).fetchone()
    if first is None or second is None:
        raise DomainError("segment_not_found", "One of the segments no longer exists", 404)
    if first["machine_id"] != second["machine_id"] or first["plant_id"] != second["plant_id"]:
        raise DomainError("invalid_merge", "Only segments on the same machine can be merged", 422)
    a, b = sorted([first, second], key=lambda r: r["start_ts"])
    if a["end_ts"] is None or a["end_ts"] != b["start_ts"]:
        raise DomainError(
            "invalid_merge",
            "Only two segments whose boundaries touch exactly can be merged",
            422,
        )

    claim_ids = _active_claim_ids(conn, [a["id"], b["id"]])
    sources: list[str] = []
    for seg in (a, b):
        for source_id in json.loads(seg["source_stop_ids"] or "[]"):
            if source_id not in sources:
                sources.append(source_id)

    conn.execute("DELETE FROM segments WHERE id IN (?, ?)", (a["id"], b["id"]))
    new_id = _insert_segment(
        conn,
        plant_id=a["plant_id"],
        machine_id=a["machine_id"],
        start_ts=a["start_ts"],
        end_ts=b["end_ts"],
        source_stop_ids=sources,
        now=now,
    )
    _link_claims_to_segment(conn, new_id, claim_ids, now)

    op_id = str(uuid.uuid4())
    detail = {
        "op_id": op_id,
        "merged": [
            {"id": a["id"], "start_ts": a["start_ts"], "end_ts": a["end_ts"], "accepted_claim_id": a["accepted_claim_id"]},
            {"id": b["id"], "start_ts": b["start_ts"], "end_ts": b["end_ts"], "accepted_claim_id": b["accepted_claim_id"]},
        ],
        "new_segment_id": new_id,
        "carried_claim_ids": claim_ids,
        "actor_id": actor_id,
        "reason": reason,
        "at": now,
    }
    conn.execute(
        "INSERT INTO structural_ops(id, plant_id, machine_id, op_type, actor_id, created_at, reason, detail_json) "
        "VALUES (?, ?, ?, 'merge', ?, ?, ?, ?)",
        (op_id, a["plant_id"], a["machine_id"], actor_id, now, reason, canonical_json(detail)),
    )
    return {"op_id": op_id, "segment_ids": [new_id], "detail": detail}


def find_merge_candidates(conn: sqlite3.Connection, window_start: int, window_end: int) -> list[dict]:
    """Adjacent current segments on the same machine where at least one touches the shift."""
    rows = conn.execute(
        "SELECT s.*, m.name AS machine_name, m.cell_id AS cell_id FROM segments s "
        "JOIN machines m ON m.id = s.machine_id ORDER BY s.machine_id, s.start_ts, s.id"
    ).fetchall()
    by_machine: dict[str, list] = {}
    for row in rows:
        by_machine.setdefault(row["machine_id"], []).append(row)
    candidates: list[dict] = []
    for machine_id, segs in by_machine.items():
        for left, right in zip(segs, segs[1:]):
            if left["end_ts"] is None or left["end_ts"] != right["start_ts"]:
                continue
            left_in = ranges_overlap(left["start_ts"], left["end_ts"], window_start, window_end)
            right_in = ranges_overlap(right["start_ts"], right["end_ts"], window_start, window_end)
            if not (left_in or right_in):
                continue
            source_ids: list[str] = []
            for seg in (left, right):
                for sid in json.loads(seg["source_stop_ids"] or "[]"):
                    if sid not in source_ids:
                        source_ids.append(sid)
            candidates.append(
                {
                    "machine_id": machine_id,
                    "machine_name": left["machine_name"],
                    "cell_id": left["cell_id"],
                    "segment_ids": [left["id"], right["id"]],
                    "source_stop_ids": source_ids,
                    "start_ts": left["start_ts"],
                    "end_ts": right["end_ts"],
                    "boundary_ts": left["end_ts"],
                }
            )
    return candidates
