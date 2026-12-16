-- Migration 0009: every key has an expiry (M14, ADR-0022).
--
-- SQLite cannot add a NOT NULL column without a constant default, so the
-- table is rebuilt, which lets the schema itself refuse a key with no
-- expiry. Sessions reference api_keys, so the order matters: the keys are
-- copied aside, the table is dropped and made again under its own name,
-- and the keys go back with their ids. The references are checked when
-- this transaction commits, and each returning key satisfies the ones
-- that pointed at it. Renaming a new table into place would not: SQLite
-- settles a deferred reference when its parent row is inserted, not when a
-- table changes its name.
--
-- Keys that exist now get 90 days from this moment, not from their issue
-- date, so an upgrade never ends a working key on the spot. The value is
-- written in the format the application stores, UTC ISO-8601 with
-- microseconds, which compares correctly as text.

PRAGMA defer_foreign_keys = ON;

CREATE TABLE api_keys_moving AS
SELECT id, principal_id, prefix, key_hash, revoked_at, version, created_at, updated_at,
       strftime('%Y-%m-%dT%H:%M:%f', 'now', '+90 days') || '000+00:00' AS expires_at
FROM api_keys;

DROP TABLE api_keys;

CREATE TABLE api_keys (
    id           INTEGER PRIMARY KEY,
    principal_id INTEGER NOT NULL REFERENCES principals (id),
    -- Random, stored in clear: finds the row, and names the key in the audit
    -- log without exposing it.
    prefix       TEXT    NOT NULL UNIQUE CHECK (length(prefix) = 8),
    -- SHA-256 of the whole key, hex. The raw key is never stored.
    key_hash     TEXT    NOT NULL CHECK (length(key_hash) = 64),
    revoked_at   TEXT,
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    -- Fixed when the key is issued. After it, the key does not work.
    expires_at   TEXT    NOT NULL CHECK (expires_at <> '')
);

INSERT INTO api_keys
    (id, principal_id, prefix, key_hash, revoked_at, version, created_at, updated_at, expires_at)
SELECT id, principal_id, prefix, key_hash, revoked_at, version, created_at, updated_at, expires_at
FROM api_keys_moving;

DROP TABLE api_keys_moving;

CREATE INDEX ix_api_keys_principal ON api_keys (principal_id);

-- Renewing a key means issuing another: a leaked copy is not extended.
CREATE TRIGGER api_keys_expiry_is_fixed BEFORE UPDATE OF expires_at ON api_keys
BEGIN
    SELECT RAISE(ABORT, 'a key''s expiry cannot change');
END;
