from __future__ import annotations

from app.db import transaction
from app.domain.reporting import build_shift_report
from app.domain.structure import find_merge_candidates, merge_segments
from app.domain.timeutil import parse_iso
from tests.helpers import item_for

NOW = parse_iso("2026-11-11T07:00:00+05:30")


def test_shift_allocation_examples(db):
    a = build_shift_report(db, "2026-11-10", "A", now=NOW)
    b = build_shift_report(db, "2026-11-10", "B", now=NOW)
    c = build_shift_report(db, "2026-11-10", "C", now=NOW)
    next_a = build_shift_report(db, "2026-11-11", "A", now=NOW)

    # Shift A: S-1001 19m + S-1003 20m + S-1008 3m + S-1009 38m = 80m.
    assert item_for(a, "S-1003")["seconds"] == 20 * 60
    assert item_for(a, "S-1008")["seconds"] == 3 * 60
    assert item_for(a, "S-1009")["seconds"] == 38 * 60
    assert a["total_seconds"] == 80 * 60

    # Shift B: S-1003 25m + S-1004 15m + S-1005 30m = 70m.
    assert item_for(b, "S-1003")["seconds"] == 25 * 60
    assert item_for(b, "S-1004")["seconds"] == 15 * 60
    assert item_for(b, "S-1005")["seconds"] == 30 * 60
    assert b["total_seconds"] == 70 * 60

    # Shift C: S-1005 30m + S-1006 22:50–06:00 (430m) + S-1007 20m = 480m.
    assert item_for(c, "S-1005")["seconds"] == 30 * 60
    assert item_for(c, "S-1006")["seconds"] == 430 * 60
    assert item_for(c, "S-1007")["seconds"] == 20 * 60
    assert c["total_seconds"] == 480 * 60

    # S-1007's second half belongs to the next day's shift A. The still-open
    # S-1006 also spills into that shift (06:00–07:00 as at NOW).
    assert item_for(next_a, "S-1007")["seconds"] == 20 * 60
    assert item_for(next_a, "S-1006")["seconds"] == 60 * 60
    assert item_for(next_a, "S-1006")["ongoing"] is True
    assert next_a["total_seconds"] == (20 + 60) * 60


def test_s1005_crosses_b_and_c_by_thirty_minutes_each(db):
    b = build_shift_report(db, "2026-11-10", "B", now=NOW)
    c = build_shift_report(db, "2026-11-10", "C", now=NOW)
    s1005_b = item_for(b, "S-1005")
    s1005_c = item_for(c, "S-1005")
    assert s1005_b["seconds"] == 30 * 60
    assert s1005_c["seconds"] == 30 * 60
    assert s1005_b["clip_start_ts"] == parse_iso("2026-11-10T21:30:00+05:30")
    assert s1005_b["clip_end_ts"] == parse_iso("2026-11-10T22:00:00+05:30")
    assert s1005_c["clip_start_ts"] == parse_iso("2026-11-10T22:00:00+05:30")
    assert s1005_c["clip_end_ts"] == parse_iso("2026-11-10T22:30:00+05:30")


def test_open_stop_clips_at_live_now_then_at_shift_end(db):
    live_now = parse_iso("2026-11-10T23:10:00+05:30")
    live = build_shift_report(db, "2026-11-10", "C", now=live_now)
    open_item = item_for(live, "S-1006")
    assert open_item["ongoing"] is True
    assert open_item["seconds"] == 20 * 60
    # A future stop (S-1007 starts tomorrow 05:40) is not reported before it starts.
    assert all("S-1007" not in item["source_stop_ids"] for item in live["items"])

    later = build_shift_report(db, "2026-11-10", "C", now=NOW)
    assert item_for(later, "S-1006")["seconds"] == 430 * 60
    assert any(w["type"] == "ongoing" for w in later["warnings"])


def test_merge_candidates_include_both_adjacent_pairs(db):
    ws_b, we_b = build_shift_report(db, "2026-11-10", "B", now=NOW)["shift_start_ts"], build_shift_report(db, "2026-11-10", "B", now=NOW)["shift_end_ts"]
    ws_a, we_a = build_shift_report(db, "2026-11-10", "A", now=NOW)["shift_start_ts"], build_shift_report(db, "2026-11-10", "A", now=NOW)["shift_end_ts"]
    candidates_b = {tuple(c["source_stop_ids"]) for c in find_merge_candidates(db, ws_b, we_b)}
    candidates_a = {tuple(c["source_stop_ids"]) for c in find_merge_candidates(db, ws_a, we_a)}
    assert ("S-1003", "S-1004") in candidates_b
    assert ("S-1008", "S-1009") in candidates_a
    # S-1003 touches shift A, so its adjacent S-1004 is offered there as a candidate too.
    assert ("S-1003", "S-1004") in candidates_a


def test_merge_s1003_and_s1004_across_boundary_keeps_both_source_ids(db):
    b = build_shift_report(db, "2026-11-10", "B", now=NOW)
    left = item_for(b, "S-1003")
    right = item_for(b, "S-1004")
    with transaction(db):
        result = merge_segments(
            db,
            segment_ids=[left["segment_id"], right["segment_id"]],
            actor_id="anitha",
            now=NOW,
        )
    merged_id = result["segment_ids"][0]
    a_after = build_shift_report(db, "2026-11-10", "A", now=NOW)
    b_after = build_shift_report(db, "2026-11-10", "B", now=NOW)
    merged_b = [i for i in b_after["items"] if i["segment_id"] == merged_id][0]
    merged_a = [i for i in a_after["items"] if i["segment_id"] == merged_id][0]
    assert merged_b["seconds"] == 40 * 60
    assert merged_a["seconds"] == 20 * 60
    assert merged_b["source_stop_ids"] == ["S-1003", "S-1004"]
    assert db.execute("SELECT COUNT(*) AS n FROM feed_stops WHERE source_stop_id IN ('S-1003','S-1004')").fetchone()["n"] == 2
    assert db.execute("SELECT COUNT(*) AS n FROM segments WHERE id IN (?, ?)", (left["segment_id"], right["segment_id"])).fetchone()["n"] == 0


def test_merge_s1008_and_s1009_is_41_minutes(db):
    a = build_shift_report(db, "2026-11-10", "A", now=NOW)
    first = item_for(a, "S-1008")
    second = item_for(a, "S-1009")
    with transaction(db):
        result = merge_segments(
            db,
            segment_ids=[second["segment_id"], first["segment_id"]],
            actor_id="anitha",
            now=NOW,
        )
    after = build_shift_report(db, "2026-11-10", "A", now=NOW)
    merged = [i for i in after["items"] if i["segment_id"] == result["segment_ids"][0]][0]
    assert merged["seconds"] == 41 * 60
    assert merged["source_stop_ids"] == ["S-1008", "S-1009"]
    assert after["total_seconds"] == 80 * 60  # merging does not change total downtime


def test_zero_downtime_shift_has_null_tagged_pct(db):
    report = build_shift_report(db, "2026-11-12", "A", now=NOW)
    assert report["total_seconds"] == 0
    assert report["tagged_pct"] is None
    assert report["drivers"] == []
