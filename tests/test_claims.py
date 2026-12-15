from __future__ import annotations

from tests.helpers import claim_payload, item_for

DATE = "2026-11-10"


def _state(client, date=DATE, shift="A"):
    response = client.get(f"/api/tablet/state?date={date}&shift={shift}")
    assert response.status_code == 200, response.text
    return response.json()


def _workbench(client, date=DATE, shift="A"):
    response = client.get(f"/api/workbench?date={date}&shift={shift}")
    assert response.status_code == 200, response.text
    return response.json()


def test_operator_claim_is_provisional_until_supervisor_accepts(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")

    state = _state(ravi, shift="A")
    s1003 = item_for(state["report"], "S-1003")
    assert s1003["state"] == "untagged"

    payload = claim_payload(s1003, operator_id="ravi")
    created = ravi.post("/api/claims", json=payload)
    assert created.status_code == 200, created.text
    assert created.json()["claim"]["complete"] is True
    assert created.json()["duplicate"] is False

    before_accept = _workbench(anitha, shift="A")
    item_a = item_for(before_accept["report"], "S-1003")
    assert item_a["state"] == "provisional"
    assert before_accept["report"]["tagged_seconds"] == 0
    assert before_accept["report"]["tagged_pct"] == 0.0
    assert before_accept["report"]["drivers"] == []
    assert item_a["claims"][0]["author_id"] == "ravi"

    accepted = anitha.post(
        f"/api/segments/{item_a['segment_id']}/resolve", json={"claim_id": payload["id"]}
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["state"] == "tagged"

    after_a = _workbench(anitha, shift="A")
    after_b = _workbench(anitha, shift="B")
    item_a = item_for(after_a["report"], "S-1003")
    item_b = item_for(after_b["report"], "S-1003")
    assert item_a["state"] == "tagged"
    assert item_b["state"] == "tagged"
    assert item_a["seconds"] == 20 * 60
    assert item_b["seconds"] == 25 * 60
    assert after_a["report"]["tagged_seconds"] == 20 * 60
    assert after_a["report"]["tagged_pct"] == 25.0  # 20m of 80m
    assert after_b["report"]["tagged_seconds"] == 25 * 60
    assert after_b["report"]["tagged_pct"] == 35.71  # 25m of 70m
    assert after_a["report"]["drivers"][0]["reason_label"] == "Waiting for material"
    assert after_a["report"]["drivers"][0]["subreason_label"] == "Raw material unavailable"
    assert after_a["report"]["drivers"][0]["seconds"] == 20 * 60


def test_conflicting_offline_style_claims_become_disputed_and_preserve_both(client_factory, login, db):
    ravi = client_factory()
    meena = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(meena, "meena", "2222", "TAB-C2")
    login(anitha, "anitha", "4444")

    s1003 = item_for(_state(ravi)["report"], "S-1003")
    material = claim_payload(s1003, operator_id="ravi", capture_mode="offline")
    breakdown = claim_payload(
        s1003,
        operator_id="meena",
        capture_mode="offline",
        reason_code="machine_breakdown",
        subreason_code="electrical_fault",
        part_number=None,
    )
    assert ravi.post("/api/claims", json=material).status_code == 200
    assert meena.post("/api/claims", json=breakdown).status_code == 200

    item = item_for(_workbench(anitha)["report"], "S-1003")
    assert item["state"] == "disputed"
    assert item["accepted_claim_id"] is None
    assert {c["author_id"] for c in item["claims"]} == {"ravi", "meena"}
    report_a = _workbench(anitha, shift="A")["report"]
    report_b = _workbench(anitha, shift="B")["report"]
    assert report_a["disputed_seconds"] == 20 * 60
    assert report_a["tagged_seconds"] == 0
    assert report_b["disputed_seconds"] == 25 * 60
    assert report_b["tagged_seconds"] == 0

    resolved = anitha.post(
        f"/api/segments/{item['segment_id']}/resolve", json={"claim_id": breakdown["id"]}
    )
    assert resolved.status_code == 200, resolved.text
    item_after = item_for(_workbench(anitha)["report"], "S-1003")
    assert item_after["state"] == "tagged"
    assert item_after["accepted_claim_id"] == breakdown["id"]
    assert [c["author_id"] for c in item_after["claims"]] == ["meena"]
    links = {
        r["claim_id"]: r["link_status"]
        for r in db.execute(
            "SELECT claim_id, link_status FROM segment_claims WHERE segment_id = ?",
            (item["segment_id"],),
        ).fetchall()
    }
    assert links[material["id"]] == "dismissed"
    assert links[breakdown["id"]] == "active"


def test_identical_claims_are_not_disputed_and_keep_both_authors(client_factory, login):
    ravi = client_factory()
    meena = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(meena, "meena", "2222", "TAB-C2")
    login(anitha, "anitha", "4444")
    s1004 = item_for(_state(ravi, shift="B")["report"], "S-1004")
    first = claim_payload(s1004, operator_id="ravi")
    second = claim_payload(s1004, operator_id="meena")
    assert ravi.post("/api/claims", json=first).status_code == 200
    assert meena.post("/api/claims", json=second).status_code == 200

    item = item_for(_workbench(anitha, shift="B")["report"], "S-1004")
    assert item["state"] == "provisional"  # two identical claims, not disputed
    assert len(item["claims"]) == 2
    assert {c["author_id"] for c in item["claims"]} == {"ravi", "meena"}

    resolved = anitha.post(
        f"/api/segments/{item['segment_id']}/resolve", json={"claim_id": first["id"]}
    )
    assert resolved.status_code == 200, resolved.text
    item = item_for(_workbench(anitha, shift="B")["report"], "S-1004")
    assert item["state"] == "tagged"
    assert len(item["claims"]) == 2
    assert {c["author_id"] for c in item["claims"]} == {"ravi", "meena"}
    assert [c["id"] for c in item["claims"] if c["is_accepted"]] == [first["id"]]


def test_incomplete_claim_is_provisional_and_cannot_be_accepted(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    s1004 = item_for(_state(ravi, shift="B")["report"], "S-1004")

    # Controller/software requires a comment of at least ten characters.
    payload = claim_payload(
        s1004,
        reason_code="machine_breakdown",
        subreason_code="controller_software",
        part_number=None,
        comment="short",
    )
    assert ravi.post("/api/claims", json=payload).status_code == 200
    wb = _workbench(anitha, shift="B")
    item = item_for(wb["report"], "S-1004")
    assert item["state"] == "provisional"
    assert item["claims"][0]["complete"] is False
    assert "A comment of at least 10 characters is required" in item["issues"]

    rejected = anitha.post(
        f"/api/segments/{item['segment_id']}/resolve", json={"claim_id": payload["id"]}
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "incomplete_claim"

    direct = anitha.post(
        f"/api/segments/{item['segment_id']}/resolve",
        json={
            "reason_version": "v3",
            "reason_code": "machine_breakdown",
            "subreason_code": "controller_software",
            "comment": "Controller lost program position",
        },
    )
    assert direct.status_code == 200, direct.text
    item = item_for(_workbench(anitha, shift="B")["report"], "S-1004")
    assert item["state"] == "tagged"
    assert item["accepted_claim_id"] == direct.json()["accepted_claim_id"]
    assert [c["author_id"] for c in item["claims"]] == ["anitha"]


def test_part_number_rule_and_subreason_required(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    s1004 = item_for(_state(ravi, shift="B")["report"], "S-1004")

    no_sub = claim_payload(s1004, subreason_code=None, part_number="PN-12345")
    assert ravi.post("/api/claims", json=no_sub).status_code == 200
    bad_pn = claim_payload(s1004, part_number="PN-123")
    assert ravi.post("/api/claims", json=bad_pn).status_code == 200
    item = item_for(_workbench(anitha, shift="B")["report"], "S-1004")
    # Two different claims (missing sub-reason vs invalid part number) are disputed.
    assert item["state"] == "disputed"
    assert any("sub-reason" in issue for issue in item["issues"])
    assert any("PN-12345" in issue for issue in item["issues"])


def test_operator_cannot_use_supervisor_only_reason(client_factory, login):
    ravi = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    s1003 = item_for(_state(ravi)["report"], "S-1003")
    payload = claim_payload(
        s1003,
        reason_code="planned_no_prod",
        subreason_code="no_order_holiday_trial_run",
        part_number=None,
    )
    response = ravi.post("/api/claims", json=payload)
    assert response.status_code == 403
    assert response.json()["code"] == "supervisor_only"


def test_supervisor_can_record_planned_no_production(client_factory, login):
    anitha = client_factory()
    login(anitha, "anitha", "4444")
    s1005_b = item_for(_workbench(anitha, shift="B")["report"], "S-1005")
    response = anitha.post(
        f"/api/segments/{s1005_b['segment_id']}/resolve",
        json={
            "reason_version": "v3",
            "reason_code": "planned_no_prod",
            "subreason_code": "no_order_holiday_trial_run",
        },
    )
    assert response.status_code == 200, response.text
    item = item_for(_workbench(anitha, shift="B")["report"], "S-1005")
    assert item["state"] == "tagged"
    assert item["reason_label"] == "Planned maint / No prod"
    assert item["claims"][0]["author_id"] == "anitha"


def test_unknown_taxonomy_code_is_preserved_and_flagged_provisional(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    s1004 = item_for(_state(ravi, shift="B")["report"], "S-1004")
    payload = claim_payload(
        s1004,
        reason_version="v4",
        reason_code="future_reason",
        subreason_code="future_sub",
        part_number=None,
    )
    created = ravi.post("/api/claims", json=payload)
    assert created.status_code == 200, created.text
    item = item_for(_workbench(anitha, shift="B")["report"], "S-1004")
    claim = item["claims"][0]
    assert item["state"] == "provisional"
    assert claim["reason_code"] == "future_reason"
    assert claim["reason_version"] == "v4"
    assert claim["known_taxonomy"] is False
    assert "unknown v4 code" in claim["reason_label"]
    rejected = anitha.post(
        f"/api/segments/{item['segment_id']}/resolve", json={"claim_id": payload["id"]}
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "incomplete_claim"


def test_wrong_cell_and_non_tablet_sessions_are_rejected(client_factory, login):
    ravi_c2 = client_factory()
    anitha_desktop = client_factory()
    anonymous = client_factory()
    login(ravi_c2, "ravi", "1111", "TAB-C2")
    login(anitha_desktop, "anitha", "4444")

    s1003 = item_for(_state(ravi_c2, shift="A")["report"], "S-1003")
    # M01 belongs to C1, not TAB-C2.
    payload = claim_payload(s1003, machine_id="M01")
    response = ravi_c2.post("/api/claims", json=payload)
    assert response.status_code == 403
    assert response.json()["code"] == "wrong_cell"

    # A supervisor logged in on a desktop does not have a tablet session.
    payload2 = claim_payload(s1003, operator_id="ravi")
    response = anitha_desktop.post("/api/claims", json=payload2)
    assert response.status_code == 403
    assert response.json()["code"] == "tablet_session_required"

    # Unauthenticated report access is refused.
    assert anonymous.get("/api/tablet/state").status_code == 401
    assert anonymous.get("/api/workbench").status_code == 401
    assert anonymous.post("/api/segments/x/resolve", json={"claim_id": "x"}).status_code == 401


def test_only_supervisor_can_resolve_and_manager_is_read_only(client_factory, login):
    ravi = client_factory()
    anitha = client_factory()
    suresh = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(anitha, "anitha", "4444")
    login(suresh, "suresh", "5555")
    s1003 = item_for(_state(ravi)["report"], "S-1003")
    claim = claim_payload(s1003)
    ravi.post("/api/claims", json=claim)
    segment_id = item_for(_workbench(anitha)["report"], "S-1003")["segment_id"]

    as_operator = ravi.post(f"/api/segments/{segment_id}/resolve", json={"claim_id": claim["id"]})
    assert as_operator.status_code == 403
    as_manager = suresh.post(f"/api/segments/{segment_id}/resolve", json={"claim_id": claim["id"]})
    assert as_manager.status_code == 403
    assert as_manager.json()["code"] == "supervisor_required"
    assert suresh.get("/api/workbench?date=2026-11-10&shift=A").status_code == 200
    assert suresh.get("/api/workbench?date=2026-11-10&shift=A").json()["can_act"] is False
    assert suresh.get("/api/audit").status_code == 200


def test_claim_id_is_idempotent_but_conflicting_reuse_is_rejected(client_factory, login, db):
    ravi = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    s1003 = item_for(_state(ravi)["report"], "S-1003")
    payload = claim_payload(s1003)
    first = ravi.post("/api/claims", json=payload)
    second = ravi.post("/api/claims", json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True
    assert db.execute("SELECT COUNT(*) AS n FROM claims WHERE id = ?", (payload["id"],)).fetchone()["n"] == 1

    changed = dict(payload, comment="different content")
    conflict = ravi.post("/api/claims", json=changed)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "claim_id_conflict"


def test_withdraw_own_claim_before_signoff(client_factory, login, db):
    ravi = client_factory()
    meena = client_factory()
    anitha = client_factory()
    login(ravi, "ravi", "1111", "TAB-C2")
    login(meena, "meena", "2222", "TAB-C2")
    login(anitha, "anitha", "4444")
    s1004 = item_for(_state(ravi, shift="B")["report"], "S-1004")
    payload = claim_payload(s1004, operator_id="ravi")
    ravi.post("/api/claims", json=payload)

    not_mine = meena.post(f"/api/claims/{payload['id']}/withdraw", json={"operator_id": "meena"})
    assert not_mine.status_code == 403
    withdrawn = ravi.post(f"/api/claims/{payload['id']}/withdraw", json={"operator_id": "ravi"})
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["claim"]["status"] == "withdrawn"
    assert item_for(_workbench(anitha, shift="B")["report"], "S-1004")["state"] == "untagged"
    duplicate = ravi.post(f"/api/claims/{payload['id']}/withdraw", json={"operator_id": "ravi"})
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True
    status = db.execute("SELECT status FROM claims WHERE id = ?", (payload["id"],)).fetchone()["status"]
    assert status == "withdrawn"
