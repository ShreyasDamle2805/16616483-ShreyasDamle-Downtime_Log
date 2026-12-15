"""Canonical JSON, hash-chained audit log and integrity checks."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3

from ..config import app_secret

GENESIS = "GENESIS"


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hmac_hex(message: str, secret: str | None = None) -> str:
    key = (secret if secret is not None else app_secret()).encode("utf-8")
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).hexdigest()


def last_audit_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    return row["entry_hash"] if row else GENESIS


def append_audit(
    conn: sqlite3.Connection,
    event_type: str,
    payload: dict,
    actor_id: str | None,
    created_at: int,
    secret: str | None = None,
) -> int:
    prev = last_audit_hash(conn)
    payload_json = canonical_json(payload)
    entry_hash = hmac_hex(prev + "\n" + payload_json, secret)
    cur = conn.execute(
        "INSERT INTO audit_log(event_type, actor_id, created_at, payload_json, prev_hash, entry_hash) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (event_type, actor_id, created_at, payload_json, prev, entry_hash),
    )
    return int(cur.lastrowid)


def current_change_seq(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'change_seq'").fetchone()
    return int(row["value"]) if row else 0


def bump_change(conn: sqlite3.Connection) -> int:
    seq = current_change_seq(conn) + 1
    conn.execute(
        "INSERT INTO meta(key, value) VALUES ('change_seq', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(seq),),
    )
    return seq


def verify_integrity(conn: sqlite3.Connection, secret: str | None = None) -> dict:
    """Verify the audit hash chain, snapshots and amendment links."""
    problems: list[str] = []
    prev = GENESIS
    entries = conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    by_seq: dict[int, sqlite3.Row] = {}
    for row in entries:
        by_seq[row["seq"]] = row
        if row["prev_hash"] != prev:
            problems.append(f"Audit entry {row['seq']} does not follow the previous hash")
        expected = hmac_hex(row["prev_hash"] + "\n" + row["payload_json"], secret)
        if not hmac.compare_digest(expected, row["entry_hash"]):
            problems.append(f"Audit entry {row['seq']} has an invalid signature")
        prev = row["entry_hash"]

    for s in conn.execute("SELECT * FROM signoffs ORDER BY signed_at, id").fetchall():
        if sha256_hex(s["baseline_json"]) != s["baseline_hash"]:
            problems.append(f"Snapshot {s['id']} does not match its content hash")
        entry = by_seq.get(s["audit_seq"])
        if entry is None or entry["event_type"] != "shift_signed_off":
            problems.append(f"Snapshot {s['id']} has no matching audit entry")
        else:
            try:
                payload = json.loads(entry["payload_json"])
            except ValueError:
                problems.append(f"Snapshot {s['id']} audit payload is not valid JSON")
            else:
                expected_snapshot = {
                    "baseline_hash": s["baseline_hash"],
                    "signoff_id": s["id"],
                    "business_date": s["business_date"],
                    "shift": s["shift"],
                    "signed_by": s["signed_by"],
                    "signed_at": s["signed_at"],
                    "cutoff_ts": s["cutoff_ts"],
                }
                if any(payload.get(key) != value for key, value in expected_snapshot.items()):
                    problems.append(f"Snapshot {s['id']} audit payload does not match")
        for a in conn.execute("SELECT * FROM amendments WHERE signoff_id = ?", (s["id"],)).fetchall():
            aentry = by_seq.get(a["audit_seq"])
            if aentry is None or aentry["event_type"] != "amendment":
                problems.append(f"Amendment {a['id']} has no matching audit entry")
                continue
            try:
                apayload = json.loads(aentry["payload_json"])
            except ValueError:
                problems.append(f"Amendment {a['id']} audit payload is not valid JSON")
                continue
            expected_amendment_hash = sha256_hex(
                canonical_json(
                    {
                        "id": a["id"],
                        "signoff_id": a["signoff_id"],
                        "seq": a["seq"],
                        "actor_id": a["actor_id"],
                        "created_at": a["created_at"],
                        "reason": a["reason"],
                        "kind": a["kind"],
                        "detail_json": a["detail_json"],
                        "before_json": a["before_json"],
                        "after_json": a["after_json"],
                    }
                )
            )
            if (
                apayload.get("amendment_id") != a["id"]
                or apayload.get("before_hash") != sha256_hex(a["before_json"])
                or apayload.get("after_hash") != sha256_hex(a["after_json"])
                or apayload.get("amendment_hash") != expected_amendment_hash
            ):
                problems.append(f"Amendment {a['id']} does not match its audit entry")

    return {
        "valid": len(problems) == 0,
        "audit_entries": len(entries),
        "problems": problems,
    }
