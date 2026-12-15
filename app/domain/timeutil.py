"""Time handling for fixed IST shifts. All stored timestamps are UTC epoch seconds."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")
SHIFTS = {
    "A": (time(6, 0), time(14, 0), "06:00–14:00"),
    "B": (time(14, 0), time(22, 0), "14:00–22:00"),
    "C": (time(22, 0), time(6, 0), "22:00–06:00"),
}
SHIFT_ORDER = ("A", "B", "C")


def parse_iso(value: str | int | float) -> int:
    """Parse an ISO-8601 timestamp with offset into UTC epoch seconds."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a timestamp")
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return int(dt.timestamp())


def to_ist(ts: int) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=IST)


def fmt_ist(ts: int | None, with_date: bool = True) -> str | None:
    if ts is None:
        return None
    dt = to_ist(ts)
    return dt.strftime("%Y-%m-%d %H:%M" if with_date else "%H:%M")


def parse_ist_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Date must be YYYY-MM-DD") from exc


def shift_window(business_date: str, shift: str) -> tuple[int, int]:
    """Return the UTC epoch interval [start, end) for a business date and shift."""
    if shift not in SHIFTS:
        raise ValueError("Unknown shift")
    day = parse_ist_date(business_date)
    start_clock, end_clock, _ = SHIFTS[shift]
    start = datetime.combine(day, start_clock, tzinfo=IST)
    end_day = day if shift in ("A", "B") else day + timedelta(days=1)
    end = datetime.combine(end_day, end_clock, tzinfo=IST)
    return int(start.timestamp()), int(end.timestamp())


def shift_for_ts(ts: int) -> tuple[str, str]:
    """Return (business_date, shift) containing a timestamp."""
    dt = to_ist(ts)
    minutes = dt.hour * 60 + dt.minute
    if 6 * 60 <= minutes < 14 * 60:
        return dt.date().isoformat(), "A"
    if 14 * 60 <= minutes < 22 * 60:
        return dt.date().isoformat(), "B"
    if minutes >= 22 * 60:
        return dt.date().isoformat(), "C"
    return (dt.date() - timedelta(days=1)).isoformat(), "C"


def shift_specs_for_range(start_ts: int, end_ts: int | None, now: int) -> list[tuple[str, str]]:
    """List shift specs overlapping an interval, clipping an open end at now."""
    end = end_ts if end_ts is not None else max(now, start_ts + 1)
    if end <= start_ts:
        return []
    first_day = to_ist(start_ts).date() - timedelta(days=1)
    last_day = to_ist(end - 1).date() + timedelta(days=1)
    specs: list[tuple[str, str]] = []
    day = first_day
    while day <= last_day:
        d = day.isoformat()
        for shift in SHIFT_ORDER:
            ws, we = shift_window(d, shift)
            if ws < end and we > start_ts:
                specs.append((d, shift))
        day += timedelta(days=1)
    return specs


def parse_ist_datetime(value: str) -> int:
    """Parse YYYY-MM-DD HH:MM as IST into epoch seconds."""
    try:
        dt = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValueError("Use YYYY-MM-DD HH:MM in IST") from exc
    return int(dt.replace(tzinfo=IST).timestamp())


def ranges_overlap(a_start: int, a_end: int | None, b_start: int, b_end: int | None) -> bool:
    """Half-open interval overlap. None end means open-ended (+infinity)."""
    if a_end is not None and a_end <= a_start:
        return False
    if b_end is not None and b_end <= b_start:
        return False
    a_before_b = a_end is not None and a_end <= b_start
    b_before_a = b_end is not None and b_end <= a_start
    return not (a_before_b or b_before_a)


def current_shift(now: int) -> tuple[str, str]:
    return shift_for_ts(now)
