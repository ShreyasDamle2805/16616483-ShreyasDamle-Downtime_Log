"""Supervisor operations with automatic post-sign-off amendments."""

from __future__ import annotations

import sqlite3

from ..errors import DomainError
from .audit import append_audit, bump_change
from .claims import resolve_segment
from .reporting import build_shift_report, report_summary
from .signoff import append_amendment
from .structure import merge_segments, split_segment


def _signed_overlaps(conn: sqlite3.Connection, intervals: list[tuple[int, int | None]], now: int):
    found: dict[str, sqlite3.Row] = {}
    for start_ts, end_ts in intervals:
        end_effective = end_ts if end_ts is not None else max(now, start_ts + 1)
        rows = conn.execute(
            "SELECT * FROM signoffs WHERE shift_start_ts < ? AND shift_end_ts > ? "
            "ORDER BY shift_start_ts, shift",
            (end_effective, start_ts),
        ).fetchall()
        for row in rows:
            found[row["id"]] = row
    return sorted(found.values(), key=lambda r: (r["shift_start_ts"], r["business_date"], r["shift"]))


def _summaries_for_signed(conn: sqlite3.Connection, signed_rows, now: int) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for row in signed_rows:
        report = build_shift_report(conn, row["business_date"], row["shift"], now=now)
        result[row["id"]] = report_summary(report)
    return result


def _finish_signed_changes(
    conn: sqlite3.Connection,
    *,
    signed_rows,
    before: dict[str, dict],
    now: int,
    actor_id: str,
    kind: str,
    detail: dict,
    reason: str,
) -> list[dict]:
    amendments: list[dict] = []
    for row in signed_rows:
        after_report = build_shift_report(conn, row["business_date"], row["shift"], now=now)
        after = report_summary(after_report)
        amendments.append(
            append_amendment(
                conn,
                signoff=row,
                actor_id=actor_id,
                kind=kind,
                detail={
                    **detail,
                    "business_date": row["business_date"],
                    "shift": row["shift"],
                },
                before_summary=before[row["id"]],
                after_summary=after,
                reason=reason,
                now=now,
            )
        )
    return amendments


def execute_resolve(
    conn: sqlite3.Connection,
    *,
    segment_id: str,
    actor_id: str,
    now: int,
    claim_id: str | None = None,
    direct: dict | None = None,
    reason: str | None = None,
) -> dict:
    segment = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    if segment is None:
        raise DomainError("segment_not_found", "Downtime segment not found", 404)
    signed_rows = _signed_overlaps(conn, [(segment["start_ts"], segment["end_ts"])], now)
    clean_reason = (reason or "").strip()
    if signed_rows and not clean_reason:
        raise DomainError(
            "reason_required",
            "A reason is required because this change affects a signed-off shift.",
            422,
        )
    before = _summaries_for_signed(conn, signed_rows, now)
    result = resolve_segment(
        conn, segment_id=segment_id, actor_id=actor_id, claim_id=claim_id, direct=direct, now=now
    )
    detail = {
        "action": "resolve_segment",
        "segment_id": segment_id,
        "machine_id": segment["machine_id"],
        "accepted_claim_id": result["accepted_claim_id"],
        "state": result["state"],
        "chosen_existing_claim_id": claim_id,
        "supervisor_direct": direct is not None,
        "actor_id": actor_id,
        "at": now,
    }
    amendments: list[dict] = []
    if signed_rows:
        amendments = _finish_signed_changes(
            conn,
            signed_rows=signed_rows,
            before=before,
            now=now,
            actor_id=actor_id,
            kind="claim_resolution",
            detail=detail,
            reason=clean_reason,
        )
    else:
        append_audit(conn, "segment_resolved", {**detail, "reason": clean_reason or None}, actor_id, now)
        bump_change(conn)
    return {
        **result,
        "amended_shifts": [
            {"business_date": a["detail"]["business_date"], "shift": a["detail"]["shift"], "amendment_id": a["id"]}
            for a in amendments
        ],
    }


def execute_split(
    conn: sqlite3.Connection,
    *,
    segment_id: str,
    at_ts: int,
    actor_id: str,
    now: int,
    reason: str | None = None,
) -> dict:
    segment = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    if segment is None:
        raise DomainError("segment_not_found", "Downtime segment not found", 404)
    signed_rows = _signed_overlaps(conn, [(segment["start_ts"], segment["end_ts"])], now)
    clean_reason = (reason or "").strip()
    if signed_rows and not clean_reason:
        raise DomainError(
            "reason_required",
            "A reason is required because this change affects a signed-off shift.",
            422,
        )
    before = _summaries_for_signed(conn, signed_rows, now)
    result = split_segment(
        conn, segment_id=segment_id, at_ts=at_ts, actor_id=actor_id, now=now, reason=clean_reason or None
    )
    detail = {
        "action": "split_segment",
        "machine_id": segment["machine_id"],
        "parent_segment_id": segment_id,
        "child_segment_ids": result["segment_ids"],
        "at_ts": int(at_ts),
        "actor_id": actor_id,
        "at": now,
    }
    amendments: list[dict] = []
    if signed_rows:
        amendments = _finish_signed_changes(
            conn,
            signed_rows=signed_rows,
            before=before,
            now=now,
            actor_id=actor_id,
            kind="structural_split",
            detail=detail,
            reason=clean_reason,
        )
    else:
        append_audit(conn, "segment_split", {**detail, "reason": clean_reason or None}, actor_id, now)
        bump_change(conn)
    return {
        **result,
        "amended_shifts": [
            {"business_date": a["detail"]["business_date"], "shift": a["detail"]["shift"], "amendment_id": a["id"]}
            for a in amendments
        ],
    }


def execute_merge(
    conn: sqlite3.Connection,
    *,
    segment_ids: list[str],
    actor_id: str,
    now: int,
    reason: str | None = None,
) -> dict:
    if not isinstance(segment_ids, list) or len(segment_ids) != 2:
        raise DomainError("invalid_merge", "Choose two distinct segments to merge", 422)
    rows = []
    for sid in segment_ids:
        row = conn.execute("SELECT * FROM segments WHERE id = ?", (sid,)).fetchone()
        if row is None:
            raise DomainError("segment_not_found", "One of the segments no longer exists", 404)
        rows.append(row)
    signed_rows = _signed_overlaps(conn, [(r["start_ts"], r["end_ts"]) for r in rows], now)
    clean_reason = (reason or "").strip()
    if signed_rows and not clean_reason:
        raise DomainError(
            "reason_required",
            "A reason is required because this change affects a signed-off shift.",
            422,
        )
    before = _summaries_for_signed(conn, signed_rows, now)
    result = merge_segments(
        conn, segment_ids=segment_ids, actor_id=actor_id, now=now, reason=clean_reason or None
    )
    detail = {
        "action": "merge_segments",
        "machine_id": rows[0]["machine_id"],
        "old_segment_ids": list(segment_ids),
        "new_segment_id": result["segment_ids"][0],
        "actor_id": actor_id,
        "at": now,
    }
    amendments: list[dict] = []
    if signed_rows:
        amendments = _finish_signed_changes(
            conn,
            signed_rows=signed_rows,
            before=before,
            now=now,
            actor_id=actor_id,
            kind="structural_merge",
            detail=detail,
            reason=clean_reason,
        )
    else:
        append_audit(conn, "segment_merged", {**detail, "reason": clean_reason or None}, actor_id, now)
        bump_change(conn)
    return {
        **result,
        "amended_shifts": [
            {"business_date": a["detail"]["business_date"], "shift": a["detail"]["shift"], "amendment_id": a["id"]}
            for a in amendments
        ],
    }
