-- Migration 0001: the tables M1 needs. Later milestones add theirs as new
-- numbered migrations; this file never changes once merged.

CREATE TABLE vendor_requests (
    id                INTEGER PRIMARY KEY,
    -- ADR-0002: the mail system's ID makes ingestion idempotent.
    source_message_id TEXT    NOT NULL UNIQUE CHECK (source_message_id <> ''),
    sender            TEXT    NOT NULL,
    subject           TEXT    NOT NULL,
    body              TEXT    NOT NULL,
    received_at       TEXT    NOT NULL,
    status            TEXT    NOT NULL DEFAULT 'received'
                      CHECK (status IN ('received', 'in_review', 'closed')),
    -- ADR-0003: every UPDATE states the version it expects.
    version           INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

CREATE TABLE proposed_actions (
    id            INTEGER PRIMARY KEY,
    request_id    INTEGER NOT NULL REFERENCES vendor_requests (id),
    kind          TEXT    NOT NULL CHECK (kind <> ''),
    payload       TEXT    NOT NULL CHECK (json_valid(payload)),
    status        TEXT    NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'approved', 'rejected', 'executed')),
    proposed_by   TEXT    NOT NULL CHECK (proposed_by <> ''),
    decided_by    TEXT,
    decided_at    TEXT,
    decision_note TEXT,
    version       INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    -- ADR-0001: the floor under the permission checks. Holds even for raw SQL.
    CONSTRAINT no_self_approval CHECK (decided_by IS NULL OR decided_by <> proposed_by),
    -- A pending action carries no decision; any other status carries one.
    CONSTRAINT decision_matches_status CHECK (
        (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL)
        OR (status <> 'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)
    )
);

-- The approval queue: WHERE status = 'pending' ORDER BY created_at, id.
CREATE INDEX ix_actions_queue ON proposed_actions (status, created_at, id);
-- SQLite does not index foreign keys on its own.
CREATE INDEX ix_actions_request ON proposed_actions (request_id);

CREATE TABLE audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT    NOT NULL,
    actor       TEXT    NOT NULL CHECK (actor <> ''),
    action      TEXT    NOT NULL CHECK (action <> ''),
    entity_type TEXT    NOT NULL,
    entity_id   INTEGER NOT NULL,
    detail      TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(detail))
);

-- One record's history, oldest first.
CREATE INDEX ix_audit_entity ON audit_log (entity_type, entity_id, id);

-- ADR-0004: append-only, enforced by the database rather than by convention.
CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
