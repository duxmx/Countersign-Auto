-- Migration 0006: dashboard sessions (M8, ADR-0015). The browser holds a
-- random token; only its SHA-256 hash is stored, with the key and principal
-- it belongs to. Ending a session is a version-checked update; nothing else
-- about a session may change.

CREATE TABLE web_sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash   TEXT    NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    api_key_id   INTEGER NOT NULL REFERENCES api_keys (id),
    principal_id INTEGER NOT NULL REFERENCES principals (id),
    csrf_token   TEXT    NOT NULL CHECK (length(csrf_token) >= 32),
    created_at   TEXT    NOT NULL,
    expires_at   TEXT    NOT NULL CHECK (expires_at > created_at),
    ended_at     TEXT,
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE INDEX ix_web_sessions_principal ON web_sessions (principal_id);

CREATE TRIGGER web_sessions_only_end BEFORE UPDATE ON web_sessions
WHEN NEW.token_hash IS NOT OLD.token_hash
  OR NEW.api_key_id IS NOT OLD.api_key_id
  OR NEW.principal_id IS NOT OLD.principal_id
  OR NEW.csrf_token IS NOT OLD.csrf_token
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.expires_at IS NOT OLD.expires_at
  OR (OLD.ended_at IS NOT NULL AND NEW.ended_at IS NOT OLD.ended_at)
BEGIN
    SELECT RAISE(ABORT, 'a session can only be ended, once');
END;
