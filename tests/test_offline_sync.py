from __future__ import annotations

import time
import uuid

from app.domain.timeutil import parse_iso
from tests.helpers import claim_payload, item_for

DATE = "2026-11-10"


def _tablet_segment(client, shift="A", source_id="S-1003"):
    response = client.get(f"/api/tablet/state?date={DATE}&shift={shift}")
    assert response.status_code == 200, response.text
    return item_for(response.json()["report"], source_id), response.json()


def _workbench(client, shift, source_id=None):
    response = client.get(f"/api/workbench?date={DATE}&shift={shift}")
    assert response.status_code == 200, response.text
    data = response.json()
    return item_for(data["report"], source_id) if source_id else data


def test_sync_accepts_valid_tablet_session_and_records_chosen_operator(client_factory, login, db):
    # Ravi logged in on TAB-C2, but Meena is the operator chosen at capture time.
    tablet = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    segment, _ = _tablet_segment(tablet, "B", "S-1004")
    captured = int(time.time()) - 3600
    event = claim_payload(
        segment,
        operator_id="meena",
        capture_mode="offline",
        captured_at=captured,
        source_stop_ids=["S-1004"],
    )
    before = int(time.time())
    response = tablet.post("/api/sync", json={"events": [event]})
    after = int(time.time())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 1 and body["rejected"] == 0
    result = body["results"][0]
    assert result["ok"] is True and result["duplicate"] is False
    claim = result["claim"]
    assert claim["author_id"] == "meena"
    assert claim["tablet_id"] == "TAB-C2"
    assert claim["capture_mode"] == "offline"
    assert claim["captured_at"] == captured
    assert before <= claim["received_at"] <= after
    assert claim["reason_code"] == "waiting_material"
    assert db.execute("SELECT author_id FROM claims WHERE id = ?", (event["id"],)).fetchone()["author_id"] == "meena"


def test_clock_skew_is_preserved_but_server_receipt_time_is_separate(client_factory, login):
    tablet = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    segment, _ = _tablet_segment(tablet, "B", "S-1004")
    skewed = int(time.time()) + 86400
    event = claim_payload(segment, operator_id="ravi", capture_mode="offline", captured_at=skewed)
    response = tablet.post("/api/sync", json={"events": [event]})
    assert response.status_code == 200
    claim = response.json()["results"][0]["claim"]
    assert claim["captured_at"] == skewed
    assert claim["received_at"] < skewed
    assert claim["received_at"] <= int(time.time())


def test_sync_keeps_good_events_when_others_are_rejected(client_factory, login, db):
    tablet = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    s1004, _ = _tablet_segment(tablet, "B", "S-1004")
    s1003, _ = _tablet_segment(tablet, "A", "S-1003")

    good_one = claim_payload(
        s1004, operator_id="ravi", reason_code="breaks", subreason_code="tea_meal_break", part_number=None
    )
    good_two = claim_payload(
        s1003, operator_id="meena", reason_code="machine_breakdown", subreason_code="electrical_fault", part_number=None
    )
    bad_operator = claim_payload(s1003, id=str(uuid.uuid4()), operator_id="anitha")  # supervisor is not a chosen operator
    bad_payload = dict(good_two)
    bad_payload["id"] = str(uuid.uuid4())
    bad_payload.pop("machine_id")
    wrong_cell = claim_payload(
        s1003,
        id=str(uuid.uuid4()),
        operator_id="karthik",
        machine_id="M01",
        start_ts=parse_iso("2026-11-10T06:12:00+05:30"),
        end_ts=parse_iso("2026-11-10T06:31:00+05:30"),
        source_stop_ids=["S-1001"],
    )
    response = tablet.post(
        "/api/sync",
        json={"events": [bad_operator, good_one, bad_payload, wrong_cell, good_two]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 2 and body["rejected"] == 3
    results = body["results"]
    assert [r["ok"] for r in results] == [False, True, False, False, True]
    assert results[0]["code"] == "invalid_operator" and results[0]["status"] == 422
    assert results[2]["code"] == "invalid_event" and results[2]["status"] == 422
    assert results[3]["code"] == "wrong_cell" and results[3]["status"] == 403
    assert db.execute("SELECT COUNT(*) AS n FROM claims").fetchone()["n"] == 2
    assert db.execute(
        "SELECT COUNT(*) AS n FROM claims WHERE id IN (?, ?)", (good_one["id"], good_two["id"])
    ).fetchone()["n"] == 2


def test_repeated_sync_is_idempotent(client_factory, login, db):
    tablet = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    s1004, _ = _tablet_segment(tablet, "B", "S-1004")
    event = claim_payload(s1004, operator_id="meena", capture_mode="offline")
    first = tablet.post("/api/sync", json={"events": [event]}).json()
    second = tablet.post("/api/sync", json={"events": [event]}).json()
    assert first["results"][0]["duplicate"] is False
    assert second["results"][0]["duplicate"] is True
    assert second["accepted"] == 1 and second["rejected"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM claims").fetchone()["n"] == 1
    assert db.execute("SELECT COUNT(*) AS n FROM segment_claims WHERE claim_id = ?", (event["id"],)).fetchone()["n"] == 1
    audits = db.execute("SELECT COUNT(*) AS n FROM audit_log WHERE event_type = 'claim_captured'").fetchone()["n"]
    assert audits == 1


def test_offline_claim_from_cached_parent_attaches_to_both_split_children(client_factory, login, db):
    tablet = client_factory()
    anitha = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")

    cached_segment, _ = _tablet_segment(tablet, "A", "S-1003")
    assert cached_segment["end_ts"] == parse_iso("2026-11-10T14:25:00+05:30")

    # While the tablet is "offline", a supervisor splits the stop at 14:00 (shift A/B boundary).
    parent = _workbench(anitha, "A", "S-1003")
    split = anitha.post(
        f"/api/segments/{parent['segment_id']}/split",
        json={"at_ist": "2026-11-10 14:00", "reason": "Separate shift A breakdown from shift B material wait"},
    )
    assert split.status_code == 200, split.text
    child_ids = set(split.json()["segment_ids"])

    # The queued claim was captured against the now-deleted parent segment interval.
    event = claim_payload(
        cached_segment,
        operator_id="ravi",
        capture_mode="offline",
        reason_code="waiting_material",
        subreason_code="raw_material_unavailable",
        part_number="PN-12345",
    )
    synced = tablet.post("/api/sync", json={"events": [event]})
    assert synced.status_code == 200, synced.text
    result = synced.json()["results"][0]
    assert result["ok"] is True
    assert set(result["segment_ids"]) == child_ids
    assert len(result["segment_ids"]) == 2
    links = db.execute(
        "SELECT segment_id, link_status FROM segment_claims WHERE claim_id = ? ORDER BY segment_id",
        (event["id"],),
    ).fetchall()
    assert {r["segment_id"] for r in links} == child_ids
    assert all(r["link_status"] == "active" for r in links)

    left = _workbench(anitha, "A", "S-1003")
    right = _workbench(anitha, "B", "S-1003")
    assert left["state"] == "provisional" and left["seconds"] == 20 * 60
    assert right["state"] == "provisional" and right["seconds"] == 25 * 60

    # Supervisor wants breakdown in A and material in B.
    a_claim = anitha.post(
        f"/api/segments/{left['segment_id']}/resolve",
        json={"reason_version": "v3", "reason_code": "machine_breakdown", "subreason_code": "electrical_fault"},
    )
    assert a_claim.status_code == 200, a_claim.text
    b_claim = anitha.post(
        f"/api/segments/{right['segment_id']}/resolve", json={"claim_id": event["id"]}
    )
    assert b_claim.status_code == 200, b_claim.text

    left = _workbench(anitha, "A", "S-1003")
    right = _workbench(anitha, "B", "S-1003")
    assert left["state"] == "tagged" and left["reason_code"] == "machine_breakdown"
    assert right["state"] == "tagged" and right["reason_code"] == "waiting_material"
    assert left["seconds"] == 20 * 60
    assert right["seconds"] == 25 * 60
    links = {
        (r["segment_id"], r["claim_id"]): r["link_status"]
        for r in db.execute("SELECT segment_id, claim_id, link_status FROM segment_claims").fetchall()
    }
    assert links[(right["segment_id"], event["id"])] == "active"


def test_sync_after_signoff_rejects_only_the_signed_shift_event(client_factory, login, db):
    tablet = client_factory()
    anitha = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    signed = anitha.post("/api/shifts/signoff", json={"business_date": DATE, "shift": "A"})
    assert signed.status_code == 200, signed.text

    s1003, _ = _tablet_segment(tablet, "B", "S-1003")  # segment spans A (signed) and B
    s1004, _ = _tablet_segment(tablet, "B", "S-1004")  # B only (unsigned)
    signed_event = claim_payload(s1003, operator_id="ravi", capture_mode="offline")
    unsigned_event = claim_payload(s1004, operator_id="ravi", capture_mode="offline")
    response = tablet.post("/api/sync", json={"events": [signed_event, unsigned_event]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 1 and body["rejected"] == 1
    assert body["results"][0]["ok"] is False
    assert body["results"][0]["code"] == "signed_shift"
    assert body["results"][0]["status"] == 409
    assert body["results"][1]["ok"] is True
    assert db.execute("SELECT COUNT(*) AS n FROM claims").fetchone()["n"] == 1
    assert db.execute("SELECT id FROM claims").fetchone()["id"] == unsigned_event["id"]


def test_sync_requires_a_valid_tablet_session(client_factory, login, db):
    anitha_desktop = client_factory()
    login(anitha_desktop, "anitha", "4444")
    no_tablet = anitha_desktop.post("/api/sync", json={"events": []})
    assert no_tablet.status_code == 403
    assert no_tablet.json()["code"] == "tablet_session_required"

    tablet = client_factory()
    login(tablet, "ravi", "1111", "TAB-C2")
    assert tablet.post("/api/sync", json={"events": []}).status_code == 200
    assert tablet.post("/api/auth/logout").status_code == 200
    revoked = tablet.post("/api/sync", json={"events": []})
    assert revoked.status_code == 401
    assert revoked.json()["code"] == "unauthenticated"

    # Expired sessions fail the same way even if not explicitly logged out.
    tablet2 = client_factory()
    login(tablet2, "ravi", "1111", "TAB-C2")
    db.execute("UPDATE sessions SET expires_at = 1 WHERE revoked_at IS NULL")
    expired = tablet2.post("/api/sync", json={"events": []})
    assert expired.status_code == 401
