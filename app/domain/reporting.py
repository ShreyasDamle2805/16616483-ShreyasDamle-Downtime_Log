"""Shift reports: exact shift allocation and the four-state summary."""

from __future__ import annotations

import json
import sqlite3
import time

from .claims import claim_answer, segment_state
from .timeutil import SHIFTS, shift_window


def _segment_rows(conn: sqlite3.Connection, window_start: int, window_end: int, cell_id: str | None):
    sql = (
        "SELECT s.*, m.cell_id AS cell_id, m.name AS machine_name, c.name AS cell_name "
        "FROM segments s JOIN machines m ON m.id = s.machine_id "
        "JOIN cells c ON c.id = m.cell_id "
        "WHERE s.start_ts < ? AND (s.end_ts IS NULL OR s.end_ts > ?) "
    )
    params: list = [window_end, window_start]
    if cell_id is not None:
        sql += "AND m.cell_id = ? "
        params.append(cell_id)
    sql += "ORDER BY m.cell_id, m.name, s.start_ts, s.id"
    return conn.execute(sql, tuple(params)).fetchall()


def build_shift_report(
    conn: sqlite3.Connection,
    business_date: str,
    shift: str,
    *,
    now: int | None = None,
    cell_id: str | None = None,
) -> dict:
    """Compute the current report for a fixed IST shift.

    An open segment is clipped at ``now`` live, or at the shift end for a completed
    shift. Allocation uses stop time only, never claim receipt time.
    """
    if shift not in SHIFTS:
        raise ValueError("Unknown shift")
    ws, we = shift_window(business_date, shift)
    now = int(time.time()) if now is None else int(now)
    rows = _segment_rows(conn, ws, we, cell_id)
    items: list[dict] = []
    totals = {"tagged": 0, "provisional": 0, "disputed": 0, "untagged": 0}
    drivers: dict[tuple, dict] = {}
    warnings: list[dict] = []

    for seg in rows:
        open_ended = seg["end_ts"] is None
        # Never report downtime in the future: both closed and open stops clip at "now".
        effective_end = seg["end_ts"] if not open_ended else now
        clip_start = max(seg["start_ts"], ws)
        clip_end = min(effective_end, now, we)
        if clip_end <= clip_start:
            continue
        seconds = clip_end - clip_start
        derived = segment_state(conn, seg)
        state = derived["state"]
        totals[state] += seconds

        display = None
        if state == "tagged":
            display = derived["accepted_claim"]
        elif state == "provisional" and derived["claims"]:
            display = derived["claims"][0]

        issues: list[str] = []
        for claim in derived["claims"]:
            for issue in claim["issues"]:
                if issue not in issues:
                    issues.append(issue)

        accepted_by_name = None
        if seg["accepted_by"]:
            row = conn.execute("SELECT name FROM users WHERE id = ?", (seg["accepted_by"],)).fetchone()
            accepted_by_name = row["name"] if row else seg["accepted_by"]

        item = {
            "segment_id": seg["id"],
            "machine_id": seg["machine_id"],
            "machine_name": seg["machine_name"],
            "cell_id": seg["cell_id"],
            "cell_name": seg["cell_name"],
            "start_ts": seg["start_ts"],
            "end_ts": seg["end_ts"],
            "clip_start_ts": clip_start,
            "clip_end_ts": clip_end,
            "seconds": seconds,
            "ongoing": open_ended,
            "state": state,
            "source_stop_ids": json.loads(seg["source_stop_ids"] or "[]"),
            "accepted_claim_id": derived["accepted_claim_id"],
            "accepted_by": seg["accepted_by"] if state == "tagged" else None,
            "accepted_by_name": accepted_by_name if state == "tagged" else None,
            "accepted_at": seg["accepted_at"] if state == "tagged" else None,
            "attribution_claim_id": display["id"] if display else None,
            "reason_version": display["reason_version"] if display else None,
            "reason_code": display["reason_code"] if display else None,
            "reason_label": display["reason_label"] if display else None,
            "subreason_code": display["subreason_code"] if display else None,
            "subreason_label": display["subreason_label"] if display else None,
            "comment": display["comment"] if display else None,
            "part_number": display["part_number"] if display else None,
            "claims": derived["claims"],
            "issues": issues,
            "revision": seg["revision"],
        }
        items.append(item)

        if state != "tagged":
            if state == "untagged":
                message = "Untagged: no claim covers this downtime"
            elif state == "disputed":
                message = f"Disputed: {len(derived['claims'])} competing claims need a decision"
            elif issues:
                message = "Provisional: " + "; ".join(issues)
            else:
                message = "Provisional: waiting for supervisor acceptance"
            warnings.append(
                {
                    "type": state,
                    "segment_id": seg["id"],
                    "machine_id": seg["machine_id"],
                    "machine_name": seg["machine_name"],
                    "message": message,
                }
            )
        if open_ended:
            warnings.append(
                {
                    "type": "ongoing",
                    "segment_id": seg["id"],
                    "machine_id": seg["machine_id"],
                    "machine_name": seg["machine_name"],
                    "message": "Ongoing stop: clipped at the shift cutoff",
                }
            )

        if state == "tagged" and display is not None:
            row = conn.execute("SELECT * FROM claims WHERE id = ?", (display["id"],)).fetchone()
            key = claim_answer(row)
            entry = drivers.setdefault(
                key,
                {
                    "reason_version": display["reason_version"],
                    "reason_code": display["reason_code"],
                    "reason_label": display["reason_label"],
                    "subreason_code": display["subreason_code"],
                    "subreason_label": display["subreason_label"],
                    "seconds": 0,
                },
            )
            entry["seconds"] += seconds

    total_seconds = sum(totals.values())
    tagged_seconds = totals["tagged"]
    driver_list = sorted(
        drivers.values(), key=lambda d: (-d["seconds"], d["reason_label"], d["subreason_label"] or "")
    )
    return {
        "date": business_date,
        "shift": shift,
        "shift_start_ts": ws,
        "shift_end_ts": we,
        "generated_at": now,
        "cell_id": cell_id,
        "total_seconds": total_seconds,
        "tagged_seconds": tagged_seconds,
        "provisional_seconds": totals["provisional"],
        "disputed_seconds": totals["disputed"],
        "untagged_seconds": totals["untagged"],
        "tagged_pct": round(tagged_seconds / total_seconds * 100, 2) if total_seconds else None,
        "state_totals": totals,
        "drivers": driver_list,
        "items": items,
        "warnings": warnings,
    }


def report_summary(report: dict) -> dict:
    """Compact comparable summary used in signed snapshots and amendment before/after."""
    return {
        "total_seconds": report["total_seconds"],
        "tagged_seconds": report["tagged_seconds"],
        "provisional_seconds": report["provisional_seconds"],
        "disputed_seconds": report["disputed_seconds"],
        "untagged_seconds": report["untagged_seconds"],
        "tagged_pct": report["tagged_pct"],
        "state_totals": dict(report["state_totals"]),
        "drivers": report["drivers"],
        "warnings_count": len(report["warnings"]),
        "unresolved_items": sum(1 for i in report["items"] if i["state"] != "tagged"),
        "ongoing_items": sum(1 for i in report["items"] if i["ongoing"]),
    }
