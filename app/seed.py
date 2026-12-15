"""Reference data and sample Unit-2 data from the candidate brief."""

from __future__ import annotations

import sqlite3
import time

from .db import transaction
from .domain.ingest import ingest_stops
from .domain.timeutil import parse_iso
from .security import hash_pin

USERS = [
    ("ravi", "Ravi", "operator", "1111"),
    ("meena", "Meena", "operator", "2222"),
    ("karthik", "Karthik", "operator", "3333"),
    ("anitha", "Anitha", "supervisor", "4444"),
    ("suresh", "Suresh", "manager", "5555"),
]

CELLS = [f"C{i}" for i in range(1, 7)]

SAMPLE_STOPS = [
    {"stop_id": "S-1001", "machine": "M01", "start": "2026-11-10T06:12:00+05:30", "end": "2026-11-10T06:31:00+05:30"},
    {"stop_id": "S-1003", "machine": "M05", "start": "2026-11-10T13:40:00+05:30", "end": "2026-11-10T14:25:00+05:30"},
    {"stop_id": "S-1004", "machine": "M05", "start": "2026-11-10T14:25:00+05:30", "end": "2026-11-10T14:40:00+05:30"},
    {"stop_id": "S-1005", "machine": "M09", "start": "2026-11-10T21:30:00+05:30", "end": "2026-11-10T22:30:00+05:30"},
    {"stop_id": "S-1006", "machine": "M09", "start": "2026-11-10T22:50:00+05:30", "end": None},
    {"stop_id": "S-1007", "machine": "M13", "start": "2026-11-11T05:40:00+05:30", "end": "2026-11-11T06:20:00+05:30"},
    {"stop_id": "S-1008", "machine": "M21", "start": "2026-11-10T10:00:00+05:30", "end": "2026-11-10T10:03:00+05:30"},
    {"stop_id": "S-1009", "machine": "M21", "start": "2026-11-10T10:03:00+05:30", "end": "2026-11-10T10:41:00+05:30"},
]

# (reason code, label, supervisor only, [(subreason code, label, comment req, part req), ...])
TAXONOMY_V3 = [
    (
        "machine_breakdown",
        "Machine breakdown",
        False,
        [
            ("mechanical_fault", "Mechanical fault", False, False),
            ("electrical_fault", "Electrical fault", False, False),
            ("hydraulic_coolant", "Hydraulic/coolant", False, False),
            ("spindle_axis", "Spindle/axis", False, False),
            ("controller_software", "Controller/software", True, False),
        ],
    ),
    (
        "tooling",
        "Tooling",
        False,
        [
            ("scheduled_tool_change", "Scheduled tool change", False, False),
            ("tool_broken", "Tool broken", True, False),
            ("tool_offset_adj", "Tool offset adj", False, False),
            ("waiting_tool_room", "Waiting for tool room", False, False),
        ],
    ),
    (
        "changeover_setup",
        "Changeover / setup",
        False,
        [
            ("new_job_setup", "New job setup", False, False),
            ("fixture_change", "Fixture change", False, False),
            ("program_loading_first_piece", "Program loading & first-piece", False, False),
        ],
    ),
    (
        "waiting_material",
        "Waiting for material",
        False,
        [
            ("raw_material_unavailable", "Raw material unavailable", False, True),
            ("fixtures_gauges", "Fixtures/gauges", False, True),
            ("quality_clearance", "Quality clearance", False, True),
            ("wrong_location", "Wrong location", False, True),
        ],
    ),
    (
        "waiting_people",
        "Waiting for people",
        False,
        [
            ("operator_absent", "Operator absent", False, False),
            ("waiting_for_support", "Waiting for supervisor / maintenance / programmer", False, False),
        ],
    ),
    (
        "program_drawing",
        "Program / drawing",
        False,
        [
            ("drawing_missing_wrong_rev", "Drawing missing/wrong rev", True, False),
            ("program_error", "Program error", True, False),
            ("customer_approval", "Customer approval", True, False),
        ],
    ),
    (
        "quality_safety",
        "Quality hold / Safety",
        False,
        [
            ("quality_1st_piece", "Quality: 1st-piece", True, False),
            ("quality_inspector", "Quality: Inspector", True, False),
            ("quality_rework", "Quality: Rework", True, False),
            ("safety_near_miss", "Safety: Near miss", True, False),
            ("safety_injury", "Safety: Injury", True, False),
            ("safety_inspection", "Safety: Inspection", True, False),
        ],
    ),
    (
        "breaks",
        "Breaks",
        False,
        [
            ("tea_meal_break", "Tea/meal break", False, False),
            ("shift_handover", "Shift handover", False, False),
            ("safety_briefing", "Safety briefing", False, False),
        ],
    ),
    (
        "planned_no_prod",
        "Planned maint / No prod",
        True,
        [
            ("pm_calibration_cleaning", "PM/Calibration/Cleaning", False, False),
            ("no_order_holiday_trial_run", "No order / Holiday / Trial run", False, False),
        ],
    ),
]


def seed_reference_data(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO plants(id, name) VALUES ('UNIT2', 'Unit-2 CNC Machine Shop')")
    for index, cell in enumerate(CELLS, start=1):
        conn.execute("INSERT INTO cells(id, plant_id, name) VALUES (?, 'UNIT2', ?)", (cell, f"Cell {index}"))
        machines = [f"M{(index - 1) * 4 + n:02d}" for n in range(1, 5)]
        for machine in machines:
            conn.execute(
                "INSERT INTO machines(id, plant_id, cell_id, name) VALUES (?, 'UNIT2', ?, ?)",
                (machine, cell, machine),
            )
        conn.execute(
            "INSERT INTO tablets(id, plant_id, cell_id, label, active) VALUES (?, 'UNIT2', ?, ?, 1)",
            (f"TAB-{cell}", cell, f"Shared tablet {cell}"),
        )

    for user_id, name, role, pin in USERS:
        salt, digest = hash_pin(pin)
        conn.execute(
            "INSERT INTO users(id, name, role, pin_salt, pin_hash, active) VALUES (?, ?, ?, ?, ?, 1)",
            (user_id, name, role, salt, digest),
        )

    conn.execute("INSERT INTO taxonomy_versions(version, label) VALUES ('v3', 'Version 3')")
    for r_sort, (reason_code, reason_label, supervisor_only, subs) in enumerate(TAXONOMY_V3):
        conn.execute(
            "INSERT INTO reasons(version, code, label, supervisor_only, sort) VALUES ('v3', ?, ?, ?, ?)",
            (reason_code, reason_label, int(supervisor_only), r_sort),
        )
        for s_sort, (sub_code, sub_label, comment_required, part_required) in enumerate(subs):
            conn.execute(
                "INSERT INTO subreasons(version, reason_code, code, label, comment_required, "
                "part_number_required, sort) VALUES ('v3', ?, ?, ?, ?, ?, ?)",
                (
                    reason_code,
                    sub_code,
                    sub_label,
                    int(comment_required),
                    int(part_required),
                    s_sort,
                ),
            )


def seed_database(conn: sqlite3.Connection) -> None:
    """Seed reference data and the eight sample stops into an empty database."""
    if conn.execute("SELECT 1 FROM plants WHERE id = 'UNIT2'").fetchone():
        return
    now = int(time.time())
    with transaction(conn):
        seed_reference_data(conn)
        stops = [
            {
                "source_stop_id": item["stop_id"],
                "machine_id": item["machine"],
                "start_ts": parse_iso(item["start"]),
                "end_ts": parse_iso(item["end"]) if item["end"] is not None else None,
                "raw": item,
            }
            for item in SAMPLE_STOPS
        ]
        ingest_stops(conn, stops, now=now, actor_id=None)
