"""Machine-feed ingestion: immutable stops, open-stop closure and late-feed amendments."""

from __future__ import annotations

import json
import sqlite3
import uuid

from ..errors import DomainError
from .audit import append_audit, bump_change, canonical_json, sha256_hex
from .reporting import build_shift_report, report_summary
from .signoff import append_amendment
from .timeutil import fmt_ist, ranges_overlap

PLANT_ID = "UNIT2"


def _payload_hash(machine_id: str, start_ts: int, end_ts: int | None) -> str:
    return sha256_hex(canonical_json({"machine_id": machine_id, "start_ts": start_ts, "end_ts": end_ts}))


def _signed_rows(conn: sqlite3.Connection, intervals: list[tuple[int, int | None]], now: int):
    found: dict[str, sqlite3.Row] = {}
    for start_ts, end_ts in intervals:
        end_eff = end_ts if end_ts is not None else max(now, start_ts + 1)
        rows = conn.execute(
            "SELECT * FROM signoffs WHERE shift_start_ts < ? AND shift_end_ts > ? "
            "ORDER BY shift_start_ts, shift",
            (end_eff, start_ts),
        ).fetchall()
        for row in rows:
            found[row["id"]] = row
    return sorted(found.values(), key=lambda r: (r["shift_start_ts"], r["business_date"], r["shift"]))


def _before_summaries(conn: sqlite3.Connection, signed_rows, now: int) -> dict[str, dict]:
    return {
        row["id"]: report_summary(
            build_shift_report(conn, row["business_date"], row["shift"], now=now)
        )
        for row in signed_rows
    }


def _amend_signed(
    conn: sqlite3.Connection,
    *,
    signed_rows,
    before: dict[str, dict],
    now: int,
    kind: str,
    reason: str,
    detail: dict,
) -> list[dict]:
    amendments: list[dict] = []
    for row in signed_rows:
        after_report = build_shift_report(conn, row["business_date"], row["shift"], now=now)
        amendments.append(
            append_amendment(
                conn,
                signoff=row,
                actor_id=None,
                kind=kind,
                detail={**detail, "business_date": row["business_date"], "shift": row["shift"]},
                before_summary=before[row["id"]],
                after_summary=report_summary(after_report),
                reason=reason,
                now=now,
            )
        )
    return amendments


def _segments_containing_source(conn: sqlite3.Connection, machine_id: str, source_stop_id: str):
    matches = []
    for seg in conn.execute("SELECT * FROM segments WHERE machine_id = ?", (machine_id,)).fetchall():
        try:
            sources = json.loads(seg["source_stop_ids"] or "[]")
        except ValueError:
            sources = []
        if source_stop_id in sources:
            matches.append(seg)
    return matches


def _insert_initial_segment(conn: sqlite3.Connection, stop_id: str, machine_id: str, start_ts: int, end_ts: int | None, now: int) -> str:
    segment_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO segments(id, plant_id, machine_id, start_ts, end_ts, source_stop_ids, "
        "created_at, updated_at, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (segment_id, PLANT_ID, machine_id, start_ts, end_ts, canonical_json([stop_id]), now, now),
    )
    return segment_id


def ingest_stops(
    conn: sqlite3.Connection, stops: list[dict], *, now: int, actor_id: str | None = None
) -> list[dict]:
    """Ingest a batch inside the caller's transaction.

    Each item needs source_stop_id, machine_id, start_ts and optional end_ts/raw.
    An existing open stop may be closed; all other conflicting reuse is rejected.
    Changes touching a signed shift append a system amendment with before/after.
    """
    results: list[dict] = []
    for index, raw_stop in enumerate(stops):
        source_stop_id = str(raw_stop.get("source_stop_id") or "").strip()
        machine_id = str(raw_stop.get("machine_id") or "").strip()
        if not source_stop_id:
            raise DomainError("invalid_stop", f"Stop at position {index} has no source stop ID", 422)
        if not machine_id:
            raise DomainError("invalid_stop", f"Stop {source_stop_id} has no machine", 422)
        machine = conn.execute("SELECT * FROM machines WHERE id = ?", (machine_id,)).fetchone()
        if machine is None:
            raise DomainError("unknown_machine", f"Unknown machine '{machine_id}' for stop {source_stop_id}", 422)
        try:
            start_ts = int(raw_stop.get("start_ts"))
            raw_end = raw_stop.get("end_ts")
            end_ts = None if raw_end is None else int(raw_end)
        except (TypeError, ValueError) as exc:
            raise DomainError("invalid_stop", f"Stop {source_stop_id} has invalid timestamps", 422) from exc
        if start_ts <= 0:
            raise DomainError("invalid_stop", f"Stop {source_stop_id} has an invalid start", 422)
        if end_ts is not None and end_ts <= start_ts:
            raise DomainError("invalid_stop", f"Stop {source_stop_id} must end after it starts", 422)
        raw_json = canonical_json(raw_stop.get("raw", {
            "stop_id": source_stop_id,
            "machine": machine_id,
            "start_ts": start_ts,
            "end_ts": end_ts,
        }))

        existing = conn.execute(
            "SELECT * FROM feed_stops WHERE plant_id = ? AND source_stop_id = ?",
            (PLANT_ID, source_stop_id),
        ).fetchone()

        if existing is not None:
            same_machine_start = existing["machine_id"] == machine_id and existing["start_ts"] == start_ts
            if same_machine_start and existing["end_ts"] == end_ts:
                results.append(
                    {
                        "stop_id": source_stop_id,
                        "status": "unchanged",
                        "machine_id": machine_id,
                        "start_ts": start_ts,
                        "end_ts": end_ts,
                        "segment_ids": [],
                        "amended_shifts": [],
                    }
                )
                continue
            if not (same_machine_start and existing["end_ts"] is None and end_ts is not None):
                raise DomainError(
                    "conflicting_stop_id",
                    f"Stop '{source_stop_id}' already exists with different content",
                    409,
                )
            # Valid closure of an open stop.
            signed_rows = _signed_rows(
                conn,
                [(existing["start_ts"], None), (existing["start_ts"], end_ts)],
                now,
            )
            before = _before_summaries(conn, signed_rows, now)
            new_hash = _payload_hash(machine_id, start_ts, end_ts)
            conn.execute(
                "UPDATE feed_stops SET end_ts = ?, payload_hash = ?, raw_json = ?, ingested_at = ? WHERE id = ?",
                (end_ts, new_hash, raw_json, now, existing["id"]),
            )
            segment_ids: list[str] = []
            for seg in _segments_containing_source(conn, machine_id, source_stop_id):
                if seg["end_ts"] is None:
                    conn.execute(
                        "UPDATE segments SET end_ts = ?, updated_at = ?, revision = revision + 1 WHERE id = ?",
                        (end_ts, now, seg["id"]),
                    )
                    segment_ids.append(seg["id"])
            detail = {
                "action": "feed_stop_closed",
                "source_stop_id": source_stop_id,
                "machine_id": machine_id,
                "old_end_ts": None,
                "new_end_ts": end_ts,
                "segment_ids": segment_ids,
                "at": now,
            }
            if signed_rows:
                reason = f"Machine feed closed open stop {source_stop_id} at {fmt_ist(end_ts)} IST"
                amendments = _amend_signed(
                    conn,
                    signed_rows=signed_rows,
                    before=before,
                    now=now,
                    kind="feed_closure",
                    reason=reason,
                    detail=detail,
                )
            else:
                append_audit(conn, "feed_stop_closed", detail, actor_id, now)
                bump_change(conn)
                amendments = []
            results.append(
                {
                    "stop_id": source_stop_id,
                    "status": "closed",
                    "machine_id": machine_id,
                    "start_ts": start_ts,
                    "end_ts": end_ts,
                    "segment_ids": segment_ids,
                    "amended_shifts": [
                        {
                            "business_date": a["detail"]["business_date"],
                            "shift": a["detail"]["shift"],
                            "amendment_id": a["id"],
                        }
                        for a in amendments
                    ],
                }
            )
            continue

        # New stop: reject overlaps rather than double-count a machine's downtime.
        for other in conn.execute(
            "SELECT * FROM feed_stops WHERE machine_id = ?", (machine_id,)
        ).fetchall():
            if ranges_overlap(start_ts, end_ts, other["start_ts"], other["end_ts"]):
                raise DomainError(
                    "overlapping_stop",
                    f"Stop {source_stop_id} overlaps existing stop {other['source_stop_id']} on {machine_id}",
                    409,
                    details={"conflicting_stop_id": other["source_stop_id"]},
                )

        signed_rows = _signed_rows(conn, [(start_ts, end_ts)], now)
        before = _before_summaries(conn, signed_rows, now)
        new_hash = _payload_hash(machine_id, start_ts, end_ts)
        conn.execute(
            "INSERT INTO feed_stops(plant_id, source_stop_id, machine_id, start_ts, end_ts, payload_hash, raw_json, ingested_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (PLANT_ID, source_stop_id, machine_id, start_ts, end_ts, new_hash, raw_json, now),
        )
        segment_id = _insert_initial_segment(conn, source_stop_id, machine_id, start_ts, end_ts, now)
        detail = {
            "action": "late_feed_stop",
            "source_stop_id": source_stop_id,
            "machine_id": machine_id,
            "start_ts": start_ts,
            "end_ts": end_ts,
            "segment_id": segment_id,
            "at": now,
        }
        if signed_rows:
            reason = f"Late machine feed stop {source_stop_id} added for {machine_id}"
            amendments = _amend_signed(
                conn,
                signed_rows=signed_rows,
                before=before,
                now=now,
                kind="late_feed_stop",
                reason=reason,
                detail=detail,
            )
        else:
            append_audit(conn, "feed_stop_ingested", detail, actor_id, now)
            bump_change(conn)
            amendments = []
        results.append(
            {
                "stop_id": source_stop_id,
                "status": "ingested",
                "machine_id": machine_id,
                "start_ts": start_ts,
                "end_ts": end_ts,
                "segment_ids": [segment_id],
                "amended_shifts": [
                    {
                        "business_date": a["detail"]["business_date"],
                        "shift": a["detail"]["shift"],
                        "amendment_id": a["id"],
                    }
                    for a in amendments
                ],
            }
        )
    return results
