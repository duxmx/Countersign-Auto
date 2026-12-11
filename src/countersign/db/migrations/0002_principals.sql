-- Migration 0002: who can act (ADR-0010). A principal is the identity; it
-- may hold several API keys, stored only as hashes.

CREATE TABLE principals (
    id         INTEGER PRIMARY KEY,
    -- Recorded as the actor in every audit entry, so unique and immutable.
    name       TEXT    NOT NULL UNIQUE CHECK (name <> ''),
    -- Must match countersign.auth.permissions.Role; a test keeps them equal.
    role       TEXT    NOT NULL CHECK (role IN ('agent', 'reviewer', 'auditor', 'admin')),
    active     INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    version    INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

-- A principal's name and role never change, even by raw SQL: past audit
-- entries must keep meaning what they meant. Change of role = new principal.
CREATE TRIGGER principals_identity_is_fixed BEFORE UPDATE OF name, role ON principals
WHEN NEW.name IS NOT OLD.name OR NEW.role IS NOT OLD.role
BEGIN
    SELECT RAISE(ABORT, 'principal name and role cannot change');
END;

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
    updated_at   TEXT    NOT NULL
);

CREATE INDEX ix_api_keys_principal ON api_keys (principal_id);
