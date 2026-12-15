"""Dates, shifts and default selection derived from available feed stops."""

from __future__ import annotations

from collections import Counter
import sqlite3

from .timeutil import SHIFTS, SHIFT_ORDER, current_shift, shift_for_ts, shift_specs_for_range


def _stop_rows(conn: sqlite3.Connection, cell_id: str | None):
    sql = "SELECT fs.* FROM feed_stops fs JOIN machines m ON m.id = fs.machine_id"
    params: tuple = ()
    if cell_id is not None:
        sql += " WHERE m.cell_id = ?"
        params = (cell_id,)
    return conn.execute(sql, params).fetchall()


def _picker_specs(stop, now: int) -> set[tuple[str, str]]:
    """Shifts worth listing in a picker; an open stop only adds its start and current shift."""
    if stop["end_ts"] is not None:
        return set(shift_specs_for_range(stop["start_ts"], stop["end_ts"], now))
    return {shift_for_ts(stop["start_ts"]), current_shift(now)}


def _counts(conn: sqlite3.Connection, now: int, cell_id: str | None) -> Counter:
    counts: Counter[tuple[str, str]] = Counter()
    for stop in _stop_rows(conn, cell_id):
        for spec in _picker_specs(stop, now):
            counts[spec] += 1
    return counts


def default_selection(conn: sqlite3.Connection, now: int, cell_id: str | None = None) -> tuple[str, str]:
    """Pick the busiest (date, shift), preferring recent data on ties."""
    counts = _counts(conn, now, cell_id)
    if not counts:
        return current_shift(now)
    shift_rank = {code: index for index, code in enumerate(SHIFT_ORDER)}
    best = max(counts, key=lambda spec: (counts[spec], spec[0], shift_rank.get(spec[1], 0)))
    return best


def build_meta(conn: sqlite3.Connection, now: int, cell_id: str | None = None) -> dict:
    counts = _counts(conn, now, cell_id)
    default_date, default_shift = default_selection(conn, now, cell_id)
    today_date, today_shift = current_shift(now)
    dates = sorted({date for date, _ in counts} | {today_date}, reverse=True)
    selections = [
        {"date": date, "shift": shift, "count": counts.get((date, shift), 0)}
        for date, shift in sorted(counts, key=lambda x: (x[0], SHIFT_ORDER.index(x[1])), reverse=True)
    ]
    return {
        "now": now,
        "shifts": [
            {"code": code, "window": SHIFTS[code][2], "label": f"Shift {code} ({SHIFTS[code][2]} IST)"}
            for code in SHIFT_ORDER
        ],
        "dates": dates,
        "selections": selections,
        "default_date": default_date,
        "default_shift": default_shift,
        "current_date": today_date,
        "current_shift": today_shift,
    }
