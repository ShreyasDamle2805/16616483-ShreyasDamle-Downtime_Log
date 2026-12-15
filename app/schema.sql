-- CNC shop-floor downtime log schema (SQLite).
-- Timestamps are UTC epoch seconds. Business dates are IST dates.

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cells (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS machines (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    cell_id TEXT NOT NULL REFERENCES cells(id),
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tablets (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    cell_id TEXT NOT NULL REFERENCES cells(id),
    label TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('operator', 'supervisor', 'manager')),
    pin_salt TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    tablet_id TEXT REFERENCES tablets(id),
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS taxonomy_versions (
    version TEXT PRIMARY KEY,
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reasons (
    version TEXT NOT NULL REFERENCES taxonomy_versions(version),
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    supervisor_only INTEGER NOT NULL DEFAULT 0,
    sort INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (version, code)
);

CREATE TABLE IF NOT EXISTS subreasons (
    version TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    comment_required INTEGER NOT NULL DEFAULT 0,
    part_number_required INTEGER NOT NULL DEFAULT 0,
    sort INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (version, reason_code, code),
    FOREIGN KEY (version, reason_code) REFERENCES reasons(version, code)
);

CREATE TABLE IF NOT EXISTS feed_stops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    source_stop_id TEXT NOT NULL,
    machine_id TEXT NOT NULL REFERENCES machines(id),
    start_ts INTEGER NOT NULL,
    end_ts INTEGER,
    payload_hash TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    ingested_at INTEGER NOT NULL,
    UNIQUE (plant_id, source_stop_id)
);

CREATE INDEX IF NOT EXISTS idx_feed_machine ON feed_stops(machine_id, start_ts);

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    machine_id TEXT NOT NULL REFERENCES machines(id),
    author_id TEXT NOT NULL REFERENCES users(id),
    author_role TEXT NOT NULL,
    reason_version TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    subreason_code TEXT,
    comment TEXT,
    part_number TEXT,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER,
    source_stop_ids TEXT NOT NULL DEFAULT '[]',
    tablet_id TEXT REFERENCES tablets(id),
    capture_mode TEXT NOT NULL CHECK (capture_mode IN ('online', 'offline', 'supervisor')),
    captured_at INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'withdrawn')),
    status_changed_at INTEGER,
    supersedes_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_claims_machine_time ON claims(machine_id, start_ts, end_ts);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    machine_id TEXT NOT NULL REFERENCES machines(id),
    start_ts INTEGER NOT NULL,
    end_ts INTEGER,
    source_stop_ids TEXT NOT NULL DEFAULT '[]',
    accepted_claim_id TEXT REFERENCES claims(id),
    accepted_by TEXT REFERENCES users(id),
    accepted_at INTEGER,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_segments_machine_time ON segments(machine_id, start_ts, end_ts);

CREATE TABLE IF NOT EXISTS segment_claims (
    segment_id TEXT NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
    claim_id TEXT NOT NULL REFERENCES claims(id),
    link_status TEXT NOT NULL DEFAULT 'active' CHECK (link_status IN ('active', 'dismissed')),
    dismissed_by TEXT REFERENCES users(id),
    dismissed_at INTEGER,
    linked_at INTEGER NOT NULL,
    PRIMARY KEY (segment_id, claim_id)
);

CREATE INDEX IF NOT EXISTS idx_segment_claims_claim ON segment_claims(claim_id);

CREATE TABLE IF NOT EXISTS structural_ops (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    machine_id TEXT NOT NULL REFERENCES machines(id),
    op_type TEXT NOT NULL CHECK (op_type IN ('split', 'merge')),
    actor_id TEXT REFERENCES users(id),
    created_at INTEGER NOT NULL,
    reason TEXT,
    detail_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    actor_id TEXT,
    created_at INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signoffs (
    id TEXT PRIMARY KEY,
    plant_id TEXT NOT NULL REFERENCES plants(id),
    business_date TEXT NOT NULL,
    shift TEXT NOT NULL CHECK (shift IN ('A', 'B', 'C')),
    shift_start_ts INTEGER NOT NULL,
    shift_end_ts INTEGER NOT NULL,
    cutoff_ts INTEGER NOT NULL,
    signed_by TEXT NOT NULL REFERENCES users(id),
    signed_at INTEGER NOT NULL,
    baseline_json TEXT NOT NULL,
    baseline_hash TEXT NOT NULL,
    audit_seq INTEGER NOT NULL,
    UNIQUE (plant_id, business_date, shift)
);

CREATE INDEX IF NOT EXISTS idx_signoffs_window ON signoffs(shift_start_ts, shift_end_ts);

CREATE TABLE IF NOT EXISTS amendments (
    id TEXT PRIMARY KEY,
    signoff_id TEXT NOT NULL REFERENCES signoffs(id),
    seq INTEGER NOT NULL,
    actor_id TEXT,
    created_at INTEGER NOT NULL,
    reason TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    audit_seq INTEGER NOT NULL,
    UNIQUE (signoff_id, seq)
);

-- Signed history and audit entries are append-only even for ordinary SQL.
CREATE TRIGGER IF NOT EXISTS signoffs_no_update
BEFORE UPDATE ON signoffs
BEGIN
    SELECT RAISE(ABORT, 'signed-off snapshots are immutable');
END;

CREATE TRIGGER IF NOT EXISTS signoffs_no_delete
BEFORE DELETE ON signoffs
BEGIN
    SELECT RAISE(ABORT, 'signed-off snapshots are immutable');
END;

CREATE TRIGGER IF NOT EXISTS amendments_no_update
BEFORE UPDATE ON amendments
BEGIN
    SELECT RAISE(ABORT, 'amendments are immutable');
END;

CREATE TRIGGER IF NOT EXISTS amendments_no_delete
BEFORE DELETE ON amendments
BEGIN
    SELECT RAISE(ABORT, 'amendments are immutable');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit entries are immutable');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit entries are immutable');
END;
