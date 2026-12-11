-- Migration 0005: the action lifecycle for execution (M6, ADR-0012).
--
-- SQLite cannot change a CHECK constraint in place, so proposed_actions is
-- rebuilt: new table, copy, drop, rename. Nothing references it, so the
-- rebuild touches no other table. Indexes go with the old table and are
-- recreated under the same names.

CREATE TABLE proposed_actions_new (
    id             INTEGER PRIMARY KEY,
    request_id     INTEGER NOT NULL REFERENCES vendor_requests (id),
    kind           TEXT    NOT NULL CHECK (kind <> ''),
    payload        TEXT    NOT NULL CHECK (json_valid(payload)),
    status         TEXT    NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'approved', 'rejected', 'executing',
                                     'executed', 'failed', 'unknown')),
    proposed_by    TEXT    NOT NULL CHECK (proposed_by <> ''),
    decided_by     TEXT,
    decided_at     TEXT,
    decision_note  TEXT,
    -- Who is carrying it out, from when: set by the claim, cleared on release.
    claimed_by     TEXT,
    claimed_at     TEXT,
    executed_at    TEXT,
    -- What the other system returned, such as the ticket number.
    result         TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(result)),
    outcome_detail TEXT,
    version        INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL,
    -- ADR-0001: the floor under the permission checks. Holds even for raw SQL.
    CONSTRAINT no_self_approval CHECK (decided_by IS NULL OR decided_by <> proposed_by),
    -- A pending action carries no decision; any other status carries one.
    CONSTRAINT decision_matches_status CHECK (
        (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL)
        OR (status <> 'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)
    ),
    -- An action being carried out says by whom and since when.
    CONSTRAINT claim_matches_status CHECK (
        status <> 'executing' OR (claimed_by IS NOT NULL AND claimed_at IS NOT NULL)
    ),
    CONSTRAINT executed_has_a_time CHECK (status <> 'executed' OR executed_at IS NOT NULL)
);

INSERT INTO proposed_actions_new
    (id, request_id, kind, payload, status, proposed_by, decided_by, decided_at,
     decision_note, executed_at, version, created_at, updated_at)
SELECT id, request_id, kind, payload, status, proposed_by, decided_by, decided_at,
       decision_note, CASE WHEN status = 'executed' THEN updated_at END,
       version, created_at, updated_at
FROM proposed_actions;

DROP TABLE proposed_actions;
ALTER TABLE proposed_actions_new RENAME TO proposed_actions;

-- The same two indexes as migration 0001. The queue index also serves the
-- agent's scan of approved actions.
CREATE INDEX ix_actions_queue ON proposed_actions (status, created_at, id);
CREATE INDEX ix_actions_request ON proposed_actions (request_id);

-- The agent's scan of received requests.
CREATE INDEX ix_requests_status ON vendor_requests (status, id);

-- ADR-0012: only the transitions in the lifecycle diagram, even for raw SQL.
CREATE TRIGGER proposed_actions_transitions
BEFORE UPDATE OF status ON proposed_actions
WHEN NEW.status IS NOT OLD.status
 AND OLD.status || '>' || NEW.status NOT IN (
    'pending>approved', 'pending>rejected',
    'approved>executing',
    'executing>executed', 'executing>failed', 'executing>unknown', 'executing>approved',
    'unknown>executed', 'unknown>approved'
 )
BEGIN
    SELECT RAISE(ABORT, 'proposed_actions: status change not allowed');
END;

-- ADR-0012: what was proposed, and who decided it, never changes.
CREATE TRIGGER proposed_actions_content_is_fixed
BEFORE UPDATE ON proposed_actions
WHEN NEW.request_id IS NOT OLD.request_id
  OR NEW.kind IS NOT OLD.kind
  OR NEW.payload IS NOT OLD.payload
  OR NEW.proposed_by IS NOT OLD.proposed_by
  OR (OLD.decided_by IS NOT NULL AND NEW.decided_by IS NOT OLD.decided_by)
BEGIN
    SELECT RAISE(ABORT, 'proposed_actions: content is fixed once proposed');
END;

-- ADR-0012: a proposal, approved or not, stays as evidence.
CREATE TRIGGER proposed_actions_no_delete
BEFORE DELETE ON proposed_actions
BEGIN
    SELECT RAISE(ABORT, 'proposed_actions: rows are never deleted');
END;
