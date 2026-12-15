from __future__ import annotations

import json

import pytest

from app.db import transaction
from app.domain.audit import verify_integrity
from app.domain.ingest import ingest_stops
from app.domain.reporting import build_shift_report
from app.domain.signoff import get_signoff, sign_off_shift
from app.domain.timeutil import parse_iso
from app.errors import DomainError
from tests.helpers import item_for

NOW = parse_iso("2026-11-11T07:00:00+05:30")


def _stop(stop_id, machine, start, end=None):
    return {
        "source_stop_id": stop_id,
        "machine_id": machine,
        "start_ts": parse_iso(start),
        "end_ts": parse_iso(end) if end else None,
    }


def test_identical_redelivery_is_unchanged_without_extra_audit(db):
    before_audit = db.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
    with transaction(db):
        result = ingest_stops(
            db,
            [_stop("S-1001", "M01", "2026-11-10T06:12:00+05:30", "2026-11-10T06:31:00+05:30")],
            now=NOW,
        )
    assert result[0]["status"] == "unchanged"
    assert db.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"] == before_audit
    assert db.execute("SELECT COUNT(*) AS n FROM feed_stops").fetchone()["n"] == 8
    assert db.execute("SELECT COUNT(*) AS n FROM segments WHERE machine_id = 'M01'").fetchone()["n"] == 1


def test_reusing_source_id_with_different_content_is_rejected(db):
    with pytest.raises(DomainError) as exc:
        with transaction(db):
            ingest_stops(
                db,
                [_stop("S-1001", "M01", "2026-11-10T06:10:00+05:30", "2026-11-10T06:31:00+05:30")],
                now=NOW,
            )
    assert exc.value.code == "conflicting_stop_id"
    assert exc.value.status == 409
    assert db.execute("SELECT start_ts FROM feed_stops WHERE source_stop_id = 'S-1001'").fetchone()["start_ts"] == parse_iso("2026-11-10T06:12:00+05:30")


def test_overlapping_feed_stop_is_rejected_and_contiguous_is_allowed(db):
    with pytest.raises(DomainError) as exc:
        with transaction(db):
            ingest_stops(
                db,
                [_stop("S-2001", "M01", "2026-11-10T06:20:00+05:30", "2026-11-10T06:25:00+05:30")],
                now=NOW,
            )
    assert exc.value.code == "overlapping_stop"
    assert exc.value.status == 409
    assert db.execute("SELECT COUNT(*) AS n FROM feed_stops WHERE source_stop_id = 'S-2001'").fetchone()["n"] == 0

    with transaction(db):
        result = ingest_stops(
            db,
            [_stop("S-2002", "M01", "2026-11-10T06:31:00+05:30", "2026-11-10T06:40:00+05:30")],
            now=NOW,
        )
    assert result[0]["status"] == "ingested"
    report = build_shift_report(db, "2026-11-10", "A", now=NOW)
    assert item_for(report, "S-1001")["seconds"] == 19 * 60
    assert item_for(report, "S-2002")["seconds"] == 9 * 60
    assert report["total_seconds"] == 89 * 60  # counted once each, contiguous but not merged


def test_closing_open_stop_updates_feed_and_segment_and_report(db):
    with transaction(db):
        result = ingest_stops(
            db,
            [_stop("S-1006", "M09", "2026-11-10T22:50:00+05:30", "2026-11-10T23:10:00+05:30")],
            now=NOW,
        )
    assert result[0]["status"] == "closed"
    stop = db.execute("SELECT end_ts FROM feed_stops WHERE source_stop_id = 'S-1006'").fetchone()
    assert stop["end_ts"] == parse_iso("2026-11-10T23:10:00+05:30")
    seg = db.execute("SELECT end_ts FROM segments WHERE source_stop_ids LIKE '%S-1006%'").fetchone()
    assert seg["end_ts"] == stop["end_ts"]
    report = build_shift_report(db, "2026-11-10", "C", now=NOW)
    item = item_for(report, "S-1006")
    assert item["ongoing"] is False
    assert item["seconds"] == 20 * 60
    assert verify_integrity(db)["valid"] is True


def test_late_feed_stop_after_signoff_creates_system_amendment(db):
    with transaction(db):
        sign_off_shift(db, business_date="2026-11-10", shift="A", actor_id="anitha", now=NOW)
    baseline_before = json.loads(get_signoff(db, "2026-11-10", "A")["baseline_json"])
    assert baseline_before["total_seconds"] == 80 * 60

    late_now = NOW + 60
    with transaction(db):
        result = ingest_stops(
            db,
            [_stop("S-3001", "M02", "2026-11-10T07:00:00+05:30", "2026-11-10T07:10:00+05:30")],
            now=late_now,
        )
    assert result[0]["status"] == "ingested"
    assert result[0]["amended_shifts"][0]["shift"] == "A"

    baseline_after = json.loads(get_signoff(db, "2026-11-10", "A")["baseline_json"])
    assert baseline_after == baseline_before  # signed baseline was not rewritten
    current = build_shift_report(db, "2026-11-10", "A", now=late_now)
    assert current["total_seconds"] == 90 * 60
    assert item_for(current, "S-3001")["state"] == "untagged"
    amendment = db.execute("SELECT * FROM amendments ORDER BY seq").fetchone()
    assert amendment["kind"] == "late_feed_stop"
    assert amendment["actor_id"] is None
    assert "Late machine feed stop S-3001" in amendment["reason"]
    before = json.loads(amendment["before_json"])
    after = json.loads(amendment["after_json"])
    assert before["untagged_seconds"] == 80 * 60
    assert after["untagged_seconds"] == 90 * 60
    assert verify_integrity(db)["valid"] is True


def test_closing_open_stop_after_signoff_amends_even_when_close_is_before_shift_end(db):
    # C shift was signed with S-1006 open and counted to 06:00 (430 minutes).
    with transaction(db):
        sign_off_shift(db, business_date="2026-11-10", shift="C", actor_id="anitha", now=NOW)
    baseline = json.loads(get_signoff(db, "2026-11-10", "C")["baseline_json"])
    assert item_for(baseline, "S-1006")["seconds"] == 430 * 60
    assert item_for(baseline, "S-1006")["ongoing"] is True

    later = NOW + 120
    with transaction(db):
        result = ingest_stops(
            db,
            [_stop("S-1006", "M09", "2026-11-10T22:50:00+05:30", "2026-11-10T23:10:00+05:30")],
            now=later,
        )
    assert result[0]["amended_shifts"][0]["shift"] == "C"
    assert json.loads(get_signoff(db, "2026-11-10", "C")["baseline_json"]) == baseline
    current = build_shift_report(db, "2026-11-10", "C", now=later)
    assert item_for(current, "S-1006")["seconds"] == 20 * 60
    assert current["total_seconds"] == 70 * 60  # S-1005 30m + S-1006 20m + S-1007 20m
    amendment = db.execute("SELECT * FROM amendments WHERE kind = 'feed_closure'").fetchone()
    assert amendment is not None
    assert "closed open stop S-1006" in amendment["reason"]
    assert json.loads(amendment["after_json"])["total_seconds"] == 70 * 60
    assert verify_integrity(db)["valid"] is True


def test_batch_is_atomic_when_one_stop_is_invalid(db):
    before = db.execute("SELECT COUNT(*) AS n FROM feed_stops").fetchone()["n"]
    with pytest.raises(DomainError):
        with transaction(db):
            ingest_stops(
                db,
                [
                    _stop("S-4001", "M02", "2026-11-10T07:00:00+05:30", "2026-11-10T07:05:00+05:30"),
                    _stop("S-4002", "M01", "2026-11-10T06:15:00+05:30", "2026-11-10T06:20:00+05:30"),
                ],
                now=NOW,
            )
    assert db.execute("SELECT COUNT(*) AS n FROM feed_stops").fetchone()["n"] == before
    assert db.execute("SELECT COUNT(*) AS n FROM feed_stops WHERE source_stop_id = 'S-4001'").fetchone()["n"] == 0
