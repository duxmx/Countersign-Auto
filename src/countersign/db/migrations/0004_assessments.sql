-- Migration 0004: risk assessments (M4). Insert-only history, like
-- extractions: re-assessing adds a row, and each row records the extraction
-- it used and the policy version that scored it, so an old tier keeps its
-- original meaning after the policy changes.

CREATE TABLE assessments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id     INTEGER NOT NULL REFERENCES vendor_requests (id),
    extraction_id  INTEGER NOT NULL REFERENCES extractions (id),
    policy_version TEXT    NOT NULL CHECK (policy_version <> ''),
    score          INTEGER NOT NULL CHECK (score >= 0),
    tier           TEXT    NOT NULL CHECK (tier IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    assessment     TEXT    NOT NULL CHECK (json_valid(assessment)),
    questionnaire  TEXT    NOT NULL CHECK (json_valid(questionnaire)),
    created_by     TEXT    NOT NULL CHECK (created_by <> ''),
    created_at     TEXT    NOT NULL
);

CREATE INDEX ix_assessments_request ON assessments (request_id, id);

CREATE TRIGGER assessments_no_update BEFORE UPDATE ON assessments
BEGIN
    SELECT RAISE(ABORT, 'assessments are insert-only');
END;

CREATE TRIGGER assessments_no_delete BEFORE DELETE ON assessments
BEGIN
    SELECT RAISE(ABORT, 'assessments are insert-only');
END;
