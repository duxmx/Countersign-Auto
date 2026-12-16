-- Migration 0008: single sign-on for people (M13, ADR-0020). Microsoft
-- proves who someone is; a link to a principal says who they are here.
-- Links, enrolment codes and sign-in attempts are new tables. Dashboard
-- sessions are rebuilt so a session belongs to a key or to a link.

-- A Microsoft account linked to a principal, by tenant and object ID: both
-- fixed for the account's life, unlike its email address or user name.
CREATE TABLE principal_identities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    principal_id INTEGER NOT NULL REFERENCES principals (id),
    tenant_id    TEXT    NOT NULL CHECK (length(tenant_id) = 36 AND tenant_id = lower(tenant_id)),
    object_id    TEXT    NOT NULL CHECK (length(object_id) = 36 AND object_id = lower(object_id)),
    -- preferred_username when linked, for people to read. Never used to decide.
    username     TEXT    NOT NULL,
    linked_at    TEXT    NOT NULL,
    linked_by    TEXT    NOT NULL,
    unlinked_at  TEXT,
    unlinked_by  TEXT,
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    CHECK ((unlinked_at IS NULL) = (unlinked_by IS NULL))
);

-- One live link per account and per principal (M13-REQ-04d): one person
-- cannot reach two roles through one account.
CREATE UNIQUE INDEX ux_principal_identities_account
    ON principal_identities (tenant_id, object_id) WHERE unlinked_at IS NULL;
CREATE UNIQUE INDEX ux_principal_identities_principal
    ON principal_identities (principal_id) WHERE unlinked_at IS NULL;

-- An agent is software; a person linked to it could act as the agent
-- (M13-REQ-04e). Checked in code too; this is the floor.
CREATE TRIGGER principal_identities_people_only BEFORE INSERT ON principal_identities
WHEN (SELECT role FROM principals WHERE id = NEW.principal_id) = 'agent'
BEGIN
    SELECT RAISE(ABORT, 'an agent cannot be linked to a Microsoft account');
END;

CREATE TRIGGER principal_identities_only_end BEFORE UPDATE ON principal_identities
WHEN NEW.principal_id IS NOT OLD.principal_id
  OR NEW.tenant_id IS NOT OLD.tenant_id
  OR NEW.object_id IS NOT OLD.object_id
  OR NEW.username IS NOT OLD.username
  OR NEW.linked_at IS NOT OLD.linked_at
  OR NEW.linked_by IS NOT OLD.linked_by
  OR OLD.unlinked_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'a link can only be ended, once');
END;

-- Kept, like keys, so audit entries and sessions that cite a link resolve.
CREATE TRIGGER principal_identities_never_removed BEFORE DELETE ON principal_identities
BEGIN
    SELECT RAISE(ABORT, 'a link is ended, never deleted');
END;

-- A one-time code that lets the next Microsoft sign-in link to a principal.
-- Only its SHA-256 is stored, as for keys (ADR-0010).
CREATE TABLE enrolment_codes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    principal_id INTEGER NOT NULL REFERENCES principals (id),
    code_hash    TEXT    NOT NULL UNIQUE CHECK (length(code_hash) = 64),
    created_at   TEXT    NOT NULL,
    created_by   TEXT    NOT NULL,
    expires_at   TEXT    NOT NULL CHECK (expires_at > created_at),
    used_at      TEXT,
    cancelled_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    CHECK (used_at IS NULL OR cancelled_at IS NULL)
);

-- At most one open code per principal: issuing a new one cancels the last.
CREATE UNIQUE INDEX ux_enrolment_codes_open
    ON enrolment_codes (principal_id) WHERE used_at IS NULL AND cancelled_at IS NULL;

CREATE TRIGGER enrolment_codes_people_only BEFORE INSERT ON enrolment_codes
WHEN (SELECT role FROM principals WHERE id = NEW.principal_id) = 'agent'
BEGIN
    SELECT RAISE(ABORT, 'an agent cannot be linked to a Microsoft account');
END;

CREATE TRIGGER enrolment_codes_only_close BEFORE UPDATE ON enrolment_codes
WHEN NEW.principal_id IS NOT OLD.principal_id
  OR NEW.code_hash IS NOT OLD.code_hash
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.expires_at IS NOT OLD.expires_at
  OR OLD.used_at IS NOT NULL
  OR OLD.cancelled_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'an enrolment code can only be used or cancelled, once');
END;

-- One browser's trip to Microsoft and back. The cookie holds a random token
-- whose hash is here; state, nonce and the PKCE verifier never leave the
-- server. Once the token is valid but the account is not linked, the account
-- is held here while the person types an enrolment code.
CREATE TABLE sign_in_attempts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash    TEXT    NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    state         TEXT    NOT NULL UNIQUE CHECK (length(state) >= 32),
    nonce         TEXT    NOT NULL CHECK (length(nonce) >= 32),
    code_verifier TEXT    NOT NULL CHECK (length(code_verifier) BETWEEN 43 AND 128),
    created_at    TEXT    NOT NULL,
    expires_at    TEXT    NOT NULL CHECK (expires_at > created_at),
    -- Microsoft sent the browser back: the attempt's state cannot be used again.
    returned_at   TEXT,
    tenant_id     TEXT,
    object_id     TEXT,
    username      TEXT,
    code_tries    INTEGER NOT NULL DEFAULT 0 CHECK (code_tries BETWEEN 0 AND 5),
    ended_at      TEXT,
    version       INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    CHECK ((tenant_id IS NULL) = (object_id IS NULL)),
    CHECK ((tenant_id IS NULL) = (username IS NULL)),
    CHECK (tenant_id IS NULL OR returned_at IS NOT NULL)
);

-- Rebuild web_sessions so a session is started either with a key or with a
-- link. SQLite cannot make a column nullable in place. Rows keep their ids,
-- and the id sequence moves with them, because audit entries cite them.
CREATE TABLE web_sessions_new (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash   TEXT    NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    api_key_id   INTEGER REFERENCES api_keys (id),
    identity_id  INTEGER REFERENCES principal_identities (id),
    principal_id INTEGER NOT NULL REFERENCES principals (id),
    csrf_token   TEXT    NOT NULL CHECK (length(csrf_token) >= 32),
    created_at   TEXT    NOT NULL,
    expires_at   TEXT    NOT NULL CHECK (expires_at > created_at),
    ended_at     TEXT,
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    CHECK ((api_key_id IS NULL) <> (identity_id IS NULL))
);

INSERT INTO web_sessions_new
    (id, token_hash, api_key_id, identity_id, principal_id, csrf_token,
     created_at, expires_at, ended_at, version)
SELECT id, token_hash, api_key_id, NULL, principal_id, csrf_token,
       created_at, expires_at, ended_at, version
FROM web_sessions;

-- Dropping the old table drops its sequence row; renaming carries this one.
DELETE FROM sqlite_sequence WHERE name = 'web_sessions_new';
INSERT INTO sqlite_sequence (name, seq)
SELECT 'web_sessions_new', seq FROM sqlite_sequence WHERE name = 'web_sessions';

DROP TABLE web_sessions;
ALTER TABLE web_sessions_new RENAME TO web_sessions;

CREATE INDEX ix_web_sessions_principal ON web_sessions (principal_id);

CREATE TRIGGER web_sessions_only_end BEFORE UPDATE ON web_sessions
WHEN NEW.token_hash IS NOT OLD.token_hash
  OR NEW.api_key_id IS NOT OLD.api_key_id
  OR NEW.identity_id IS NOT OLD.identity_id
  OR NEW.principal_id IS NOT OLD.principal_id
  OR NEW.csrf_token IS NOT OLD.csrf_token
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.expires_at IS NOT OLD.expires_at
  OR (OLD.ended_at IS NOT NULL AND NEW.ended_at IS NOT OLD.ended_at)
BEGIN
    SELECT RAISE(ABORT, 'a session can only be ended, once');
END;

-- A session started with a link belongs to that link's principal.
CREATE TRIGGER web_sessions_identity_matches BEFORE INSERT ON web_sessions
WHEN NEW.identity_id IS NOT NULL
 AND (SELECT principal_id FROM principal_identities WHERE id = NEW.identity_id)
     IS NOT NEW.principal_id
BEGIN
    SELECT RAISE(ABORT, 'a session belongs to its link''s principal');
END;
