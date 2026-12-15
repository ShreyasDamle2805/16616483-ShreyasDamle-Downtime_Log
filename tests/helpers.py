from __future__ import annotations

import time
import uuid

from app.domain.timeutil import parse_iso


def item_for(report: dict, source_stop_id: str) -> dict:
    for item in report["items"]:
        if source_stop_id in item["source_stop_ids"]:
            return item
    raise AssertionError(f"No item containing {source_stop_id}: {[i['source_stop_ids'] for i in report['items']]}")


def item_starting(report: dict, machine_id: str, start_iso: str) -> dict:
    import_ts = parse_iso(start_iso)
    for item in report["items"]:
        if item["machine_id"] == machine_id and item["start_ts"] == import_ts:
            return item
    raise AssertionError(f"No {machine_id} item starting {start_iso}")


def claim_payload(segment: dict, **overrides) -> dict:
    payload = {
        "id": str(uuid.uuid4()),
        "operator_id": "ravi",
        "machine_id": segment["machine_id"],
        "start_ts": segment["start_ts"],
        "end_ts": segment["end_ts"],
        "source_stop_ids": segment.get("source_stop_ids", []),
        "reason_version": "v3",
        "reason_code": "waiting_material",
        "subreason_code": "raw_material_unavailable",
        "part_number": "PN-12345",
        "comment": None,
        "captured_at": int(time.time()),
        "capture_mode": "online",
    }
    payload.update(overrides)
    return payload


def machine_breakdown_comment(**overrides) -> dict:
    data = {
        "reason_code": "machine_breakdown",
        "subreason_code": "controller_software",
        "comment": "Controller lost its program position",
        "part_number": None,
    }
    data.update(overrides)
    return data
