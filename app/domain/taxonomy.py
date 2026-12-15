"""Versioned reason taxonomy and completeness checks."""

from __future__ import annotations

import re
import sqlite3

from ..config import TAXONOMY_VERSION

PART_NUMBER_RE = re.compile(r"^PN-\d{5}$")


def taxonomy_for(conn: sqlite3.Connection, version: str = TAXONOMY_VERSION) -> dict:
    reasons = conn.execute(
        "SELECT code, label, supervisor_only, sort FROM reasons WHERE version = ? ORDER BY sort, code",
        (version,),
    ).fetchall()
    subs = conn.execute(
        "SELECT reason_code, code, label, comment_required, part_number_required, sort "
        "FROM subreasons WHERE version = ? ORDER BY reason_code, sort, code",
        (version,),
    ).fetchall()
    grouped: dict[str, list[dict]] = {}
    for row in subs:
        grouped.setdefault(row["reason_code"], []).append(
            {
                "code": row["code"],
                "label": row["label"],
                "comment_required": bool(row["comment_required"]),
                "part_number_required": bool(row["part_number_required"]),
            }
        )
    return {
        "version": version,
        "reasons": [
            {
                "code": row["code"],
                "label": row["label"],
                "supervisor_only": bool(row["supervisor_only"]),
                "subreasons": grouped.get(row["code"], []),
            }
            for row in reasons
        ],
    }


def get_reason(conn: sqlite3.Connection, version: str, code: str):
    return conn.execute(
        "SELECT * FROM reasons WHERE version = ? AND code = ?", (version, code)
    ).fetchone()


def get_subreason(conn: sqlite3.Connection, version: str, reason_code: str, code: str):
    return conn.execute(
        "SELECT * FROM subreasons WHERE version = ? AND reason_code = ? AND code = ?",
        (version, reason_code, code),
    ).fetchone()


def check_completeness(
    conn: sqlite3.Connection,
    reason_version: str,
    reason_code: str,
    subreason_code: str | None,
    comment: str | None,
    part_number: str | None,
) -> tuple[bool, list[str], bool]:
    """Return (complete, issues, known_taxonomy). Unknown codes are never guessed."""
    issues: list[str] = []
    if not reason_version or not conn.execute(
        "SELECT 1 FROM taxonomy_versions WHERE version = ?", (reason_version,)
    ).fetchone():
        return False, [f"Unknown taxonomy version '{reason_version}'"], False

    reason = get_reason(conn, reason_version, reason_code or "")
    if reason is None:
        return False, [f"Unknown reason code '{reason_code}' for {reason_version}"], False

    subreason_code = (subreason_code or "").strip() or None
    available = conn.execute(
        "SELECT * FROM subreasons WHERE version = ? AND reason_code = ? ORDER BY sort, code",
        (reason_version, reason_code),
    ).fetchall()
    chosen = None
    if available:
        if not subreason_code:
            issues.append("A sub-reason is required")
        else:
            chosen = get_subreason(conn, reason_version, reason_code, subreason_code)
            if chosen is None:
                issues.append(f"Unknown sub-reason '{subreason_code}'")
    elif subreason_code:
        issues.append("This reason does not take a sub-reason")

    if chosen is not None:
        clean_comment = (comment or "").strip()
        if chosen["comment_required"] and len(clean_comment) < 10:
            issues.append("A comment of at least 10 characters is required")
        if chosen["part_number_required"]:
            pn = (part_number or "").strip().upper()
            if not PART_NUMBER_RE.fullmatch(pn):
                issues.append("A part number in the form PN-12345 is required")

    return len(issues) == 0, issues, True


def labels_for(
    conn: sqlite3.Connection,
    reason_version: str,
    reason_code: str,
    subreason_code: str | None,
) -> tuple[str, str | None]:
    reason = get_reason(conn, reason_version, reason_code)
    if reason is None:
        reason_label = f"{reason_code} [unknown {reason_version} code]"
    else:
        reason_label = reason["label"]
    sub_label = None
    if subreason_code:
        sub = get_subreason(conn, reason_version, reason_code, subreason_code)
        sub_label = sub["label"] if sub is not None else f"{subreason_code} [unknown sub-reason]"
    return reason_label, sub_label


def all_versions(conn: sqlite3.Connection) -> list[str]:
    return [r["version"] for r in conn.execute("SELECT version FROM taxonomy_versions ORDER BY version")]
