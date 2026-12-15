from __future__ import annotations

import json
import sqlite3

import pytest

from app.domain.audit import verify_integrity
from app.domain.timeutil import parse_iso
from tests.helpers import claim_payload, item_for

DATE = "2026-11-10"


def _login_all(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    suresh = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    login(suresh, "suresh", "5555")
    return ravi, anitha, suresh


def _workbench(client, shift="B", date=DATE):
    response = client.get(f"/api/workbench?date={date}&shift={shift}")
    assert response.status_code == 200, response.text
    return response.json()


def _report(client, shift="B", date=DATE):
    response = client.get(f"/api/reports/shift?date={date}&shift={shift}")
    assert response.status_code == 200, response.text
    return response.json()


def _signoff(client, shift="B", date=DATE):
    response = client.post("/api/shifts/signoff", json={"business_date": date, "shift": shift})
    assert response.status_code == 200, response.text
    return response.json()


def _claim(client, shift, source_id, **overrides):
    state = client.get(f"/api/tablet/state?date={DATE}&shift={shift}")
    assert state.status_code == 200, state.text
    segment = item_for(state.json()["report"], source_id)
    payload = claim_payload(segment, **overrides)
    response = client.post("/api/claims", json=payload)
    assert response.status_code == 200, response.text
    return payload, segment


def test_signoff_requires_supervisor_ended_shift_and_is_unique(client_factory, login, db):
    ravi, anitha, suresh = _login_all(client_factory, login)
    future = anitha.post("/api/shifts/signoff", json={"business_date": "2099-01-01", "shift": "A"})
    assert future.status_code == 409
    assert future.json()["code"] == "shift_not_ended"

    by_manager = suresh.post("/api/shifts/signoff", json={"business_date": DATE, "shift": "B"})
    assert by_manager.status_code == 403
    by_operator = ravi.post("/api/shifts/signoff", json={"business_date": DATE, "shift": "B"})
    assert by_operator.status_code == 403

    signed = _signoff(anitha, "B")
    assert signed["business_date"] == DATE and signed["shift"] == "B"
    assert signed["signed_by"] == "anitha"
    assert signed["baseline"]["total_seconds"] == 70 * 60
    assert signed["baseline"]["tagged_seconds"] == 0
    assert signed["baseline"]["untagged_seconds"] == 70 * 60
    assert signed["baseline"]["tagged_pct"] == 0.0
    assert signed["baseline"]["snapshot"]["cutoff_ts"] == parse_iso("2026-11-10T22:00:00+05:30")
    assert len(signed["baseline"]["warnings"]) == 3

    duplicate = anitha.post("/api/shifts/signoff", json={"business_date": DATE, "shift": "B"})
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "already_signed"
    assert db.execute("SELECT COUNT(*) AS n FROM signoffs").fetchone()["n"] == 1
    assert verify_integrity(db)["valid"] is True


def test_signoff_is_not_blocked_by_provisional_disputed_or_untagged(client_factory, login):
    ravi = client_factory()
    meena = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(meena, "meena", "2222", "TAB-C2")
    login(anitha, "anitha", "4444")
    _claim(ravi, "B", "S-1004")  # provisional, 15m
    _claim(ravi, "B", "S-1003")  # disputed once Meena adds another answer
    s1003 = item_for(_workbench(anitha, "B")["report"], "S-1003")
    other = claim_payload(s1003, operator_id="meena", reason_code="machine_breakdown", subreason_code="electrical_fault", part_number=None)
    assert meena.post("/api/claims", json=other).status_code == 200

    before = _workbench(anitha, "B")
    assert item_for(before["report"], "S-1003")["state"] == "disputed"
    assert item_for(before["report"], "S-1004")["state"] == "provisional"
    assert item_for(before["report"], "S-1005")["state"] == "untagged"

    signed = _signoff(anitha, "B")
    baseline = signed["baseline"]
    assert baseline["tagged_seconds"] == 0
    assert baseline["tagged_pct"] == 0.0
    assert baseline["provisional_seconds"] == 15 * 60
    assert baseline["disputed_seconds"] == 25 * 60
    assert baseline["untagged_seconds"] == 30 * 60
    assert baseline["total_seconds"] == 70 * 60
    warning_types = {w["type"] for w in baseline["warnings"]}
    assert {"provisional", "disputed", "untagged"}.issubset(warning_types)
    assert len(baseline["drivers"]) == 0

    after = _report(anitha, "B")
    assert after["signed"] is True
    assert after["changed_since_signoff"] is False
    assert after["delta"]["tagged_seconds"] == 0
    assert after["signoff"]["baseline"] == baseline
    assert after["integrity"]["valid"] is True


def test_post_signoff_resolution_needs_reason_and_creates_amendment_without_changing_baseline(client_factory, login, db):
    ravi, anitha, _ = _login_all(client_factory, login)
    claim, _ = _claim(ravi, "B", "S-1004")  # provisional at sign-off
    signed = _signoff(anitha, "B")
    baseline_json_before = db.execute("SELECT baseline_json FROM signoffs").fetchone()["baseline_json"]
    assert signed["baseline"]["provisional_seconds"] == 15 * 60
    segment_id = item_for(_workbench(anitha, "B")["report"], "S-1004")["segment_id"]

    no_reason = anitha.post(f"/api/segments/{segment_id}/resolve", json={"claim_id": claim["id"]})
    assert no_reason.status_code == 422
    assert no_reason.json()["code"] == "reason_required"

    resolved = anitha.post(
        f"/api/segments/{segment_id}/resolve",
        json={"claim_id": claim["id"], "reason": "Ravi's tag checked against job card the next morning"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["state"] == "tagged"
    assert resolved.json()["amended_shifts"] == [
        {"business_date": DATE, "shift": "B", "amendment_id": resolved.json()["amended_shifts"][0]["amendment_id"]}
    ]
    assert db.execute("SELECT baseline_json FROM signoffs").fetchone()["baseline_json"] == baseline_json_before

    report = _report(anitha, "B")
    assert report["signed"] is True
    assert report["changed_since_signoff"] is True
    assert report["signoff"]["baseline"]["tagged_seconds"] == 0
    assert report["signoff"]["baseline"]["provisional_seconds"] == 15 * 60
    assert report["report"]["tagged_seconds"] == 15 * 60
    assert report["report"]["provisional_seconds"] == 0
    assert report["report"]["tagged_pct"] == 21.43  # 15m of 70m
    assert report["delta"]["tagged_seconds"] == 15 * 60
    assert report["delta"]["provisional_seconds"] == -15 * 60
    assert report["delta"]["tagged_pct"] == 21.43
    assert len(report["amendments"]) == 1
    amendment = report["amendments"][0]
    assert amendment["seq"] == 1
    assert amendment["actor_name"] == "Anitha"
    assert amendment["reason"] == "Ravi's tag checked against job card the next morning"
    assert amendment["kind"] == "claim_resolution"
    assert amendment["detail"]["segment_id"] == segment_id
    assert amendment["before"]["tagged_seconds"] == 0
    assert amendment["after"]["tagged_seconds"] == 15 * 60
    assert report["integrity"]["valid"] is True
    assert verify_integrity(db)["valid"] is True

    # A second correction appends seq 2; the first amendment remains intact.
    s1005 = item_for(_workbench(anitha, "B")["report"], "S-1005")
    second = anitha.post(
        f"/api/segments/{s1005['segment_id']}/resolve",
        json={
            "reason_version": "v3",
            "reason_code": "breaks",
            "subreason_code": "shift_handover",
            "reason": "Handover added after checking the logbook",
        },
    )
    assert second.status_code == 200, second.text
    report2 = _report(anitha, "B")
    assert [a["seq"] for a in report2["amendments"]] == [1, 2]
    assert report2["report"]["tagged_seconds"] == (15 + 30) * 60
    assert report2["signoff"]["baseline"]["tagged_seconds"] == 0
    assert report2["integrity"]["valid"] is True


def test_one_correction_can_amend_two_signed_shifts(client_factory, login):
    ravi, anitha, _ = _login_all(client_factory, login)
    claim, _ = _claim(ravi, "A", "S-1003")  # segment 13:40–14:25 spans shifts A and B
    _signoff(anitha, "A")
    _signoff(anitha, "B")
    segment_id = item_for(_workbench(anitha, "A")["report"], "S-1003")["segment_id"]
    resolved = anitha.post(
        f"/api/segments/{segment_id}/resolve",
        json={"claim_id": claim["id"], "reason": "Material shortage confirmed for the whole stop"},
    )
    assert resolved.status_code == 200, resolved.text
    amended = resolved.json()["amended_shifts"]
    assert [(a["business_date"], a["shift"]) for a in amended] == [(DATE, "A"), (DATE, "B")]

    a = _report(anitha, "A")
    b = _report(anitha, "B")
    assert a["signoff"]["baseline"]["tagged_seconds"] == 0
    assert b["signoff"]["baseline"]["tagged_seconds"] == 0
    assert a["report"]["tagged_seconds"] == 20 * 60
    assert b["report"]["tagged_seconds"] == 25 * 60
    assert len(a["amendments"]) == 1 and len(b["amendments"]) == 1
    assert a["delta"]["tagged_seconds"] == 20 * 60
    assert b["delta"]["tagged_seconds"] == 25 * 60
    assert a["integrity"]["valid"] is True


def test_split_and_merge_after_signoff_require_reason_and_amend(client_factory, login, db):
    _, anitha, _ = _login_all(client_factory, login)
    _signoff(anitha, "B")
    wb = _workbench(anitha, "B")
    s1004 = item_for(wb["report"], "S-1004")
    s1003 = item_for(wb["report"], "S-1003")
    baseline_before = db.execute("SELECT baseline_json FROM signoffs").fetchone()["baseline_json"]

    no_reason = anitha.post(
        f"/api/segments/{s1004['segment_id']}/split", json={"at_ist": "2026-11-10 14:32"}
    )
    assert no_reason.status_code == 422
    assert no_reason.json()["code"] == "reason_required"

    split = anitha.post(
        f"/api/segments/{s1004['segment_id']}/split",
        json={"at_ist": "2026-11-10 14:32", "reason": "Split handover delay from tool change"},
    )
    assert split.status_code == 200, split.text
    assert split.json()["amended_shifts"][0]["shift"] == "B"
    child_ids = split.json()["segment_ids"]
    wb2 = _workbench(anitha, "B")
    assert all(i["state"] == "untagged" for i in wb2["report"]["items"])
    assert wb2["report"]["total_seconds"] == 70 * 60  # split does not change total downtime
    assert len(wb2["report"]["items"]) == 4  # S-1004 became two children
    child_items = [i for i in wb2["report"]["items"] if i["segment_id"] in child_ids]
    assert sorted(i["seconds"] for i in child_items) == [7 * 60, 8 * 60]
    assert {i["source_stop_ids"][0] for i in child_items} == {"S-1004"}

    # A split can be merged back (two adjacent children); the signed baseline stays.
    merge_back = anitha.post(
        "/api/segments/merge",
        json={"segment_ids": child_ids, "reason": "Split entered in error; restored the original stop"},
    )
    assert merge_back.status_code == 200, merge_back.text
    wb3 = _workbench(anitha, "B")
    assert wb3["report"]["total_seconds"] == 70 * 60
    assert any(i["segment_id"] == merge_back.json()["segment_ids"][0] and i["seconds"] == 15 * 60 for i in wb3["report"]["items"])
    assert db.execute("SELECT baseline_json FROM signoffs").fetchone()["baseline_json"] == baseline_before
    assert [a["seq"] for a in wb3["amendments"]] == [1, 2]
    kinds = [a["kind"] for a in wb3["amendments"]]
    assert kinds == ["structural_split", "structural_merge"]
    assert verify_integrity(db)["valid"] is True


def test_merge_candidate_s1003_s1004_and_merge_after_signoff(client_factory, login, db):
    _, anitha, _ = _login_all(client_factory, login)
    wb = _workbench(anitha, "B")
    pair = [c for c in wb["merge_candidates"] if c["source_stop_ids"] == ["S-1003", "S-1004"]]
    assert len(pair) == 1
    assert pair[0]["boundary_ts"] == parse_iso("2026-11-10T14:25:00+05:30")
    _signoff(anitha, "B")
    merged = anitha.post(
        "/api/segments/merge",
        json={"segment_ids": pair[0]["segment_ids"], "reason": "One continuous material wait"},
    )
    assert merged.status_code == 200, merged.text
    report = _report(anitha, "B")
    merged_item = [i for i in report["report"]["items"] if i["segment_id"] == merged.json()["segment_ids"][0]][0]
    assert merged_item["source_stop_ids"] == ["S-1003", "S-1004"]
    assert merged_item["seconds"] == 40 * 60
    assert report["report"]["total_seconds"] == 70 * 60
    assert report["signoff"]["baseline"]["total_seconds"] == 70 * 60
    assert len(report["amendments"]) == 1
    assert report["integrity"]["valid"] is True


def test_operator_claim_after_signoff_is_refused_and_points_to_amendment(client_factory, login):
    ravi, anitha, _ = _login_all(client_factory, login)
    _signoff(anitha, "B")
    state = ravi.get(f"/api/tablet/state?date={DATE}&shift=B").json()
    s1004 = item_for(state["report"], "S-1004")
    payload = claim_payload(s1004)
    response = ravi.post("/api/claims", json=payload)
    assert response.status_code == 409
    assert response.json()["code"] == "signed_shift"
    assert "amendment" in response.json()["detail"]


def test_database_triggers_block_update_and_delete_on_signed_records(client_factory, login, db):
    ravi, anitha, _ = _login_all(client_factory, login)
    claim, _ = _claim(ravi, "B", "S-1004")
    _signoff(anitha, "B")
    segment_id = item_for(_workbench(anitha, "B")["report"], "S-1004")["segment_id"]
    anitha.post(
        f"/api/segments/{segment_id}/resolve",
        json={"claim_id": claim["id"], "reason": "Correction after checking the job card"},
    )
    for sql in (
        "UPDATE signoffs SET signed_at = signed_at + 1",
        "DELETE FROM signoffs",
        "UPDATE amendments SET reason = 'quiet edit'",
        "DELETE FROM amendments",
        "UPDATE audit_log SET payload_json = '{}'",
        "DELETE FROM audit_log",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)


def test_integrity_detects_silent_tampering_when_triggers_are_bypassed(client_factory, login, db):
    ravi, anitha, _ = _login_all(client_factory, login)
    claim, _ = _claim(ravi, "B", "S-1004")
    _signoff(anitha, "B")
    segment_id = item_for(_workbench(anitha, "B")["report"], "S-1004")["segment_id"]
    anitha.post(
        f"/api/segments/{segment_id}/resolve",
        json={"claim_id": claim["id"], "reason": "Original correction reason"},
    )
    assert verify_integrity(db)["valid"] is True

    db.execute("DROP TRIGGER amendments_no_update")
    db.execute("UPDATE amendments SET reason = 'Rewritten without trace'")
    result = verify_integrity(db)
    assert result["valid"] is False
    assert any("Amendment" in problem for problem in result["problems"])

    # Restore the amendment content, then tamper with signed snapshot content.
    db.execute("UPDATE amendments SET reason = 'Original correction reason'")
    assert verify_integrity(db)["valid"] is True
    db.execute("DROP TRIGGER signoffs_no_update")
    baseline = db.execute("SELECT baseline_json FROM signoffs").fetchone()["baseline_json"]
    tampered = json.loads(baseline)
    tampered["tagged_seconds"] = 70 * 60
    db.execute("UPDATE signoffs SET baseline_json = ?", (json.dumps(tampered, sort_keys=True, separators=(",", ":")),))
    result = verify_integrity(db)
    assert result["valid"] is False
    assert any("content hash" in problem for problem in result["problems"])

    # Audit entry tampering breaks the hash chain signature.
    db.execute("DROP TRIGGER audit_no_update")
    db.execute("UPDATE audit_log SET payload_json = '{}' WHERE seq = 1")
    result = verify_integrity(db)
    assert result["valid"] is False
    assert any("invalid signature" in problem for problem in result["problems"])
