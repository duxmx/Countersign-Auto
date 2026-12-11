-- Migration 0003: what each extractor said about a request (M3).
-- Insert-only history: re-extracting adds a row and the newest is current,
-- so a reviewer can compare what the rules and the model each found.

CREATE TABLE extractions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id           INTEGER NOT NULL REFERENCES vendor_requests (id),
    extractor            TEXT    NOT NULL CHECK (extractor IN ('heuristic', 'llm')),
    model                TEXT,
    facts                TEXT    NOT NULL CHECK (json_valid(facts)),
    fallback_reason      TEXT,
    -- ADR-0008: a vendor name the grounding check refused, kept for the record.
    rejected_vendor_name TEXT,
    created_by           TEXT    NOT NULL CHECK (created_by <> ''),
    created_at           TEXT    NOT NULL
);

CREATE INDEX ix_extractions_request ON extractions (request_id, id);

CREATE TRIGGER extractions_no_update BEFORE UPDATE ON extractions
BEGIN
    SELECT RAISE(ABORT, 'extractions are insert-only');
END;

CREATE TRIGGER extractions_no_delete BEFORE DELETE ON extractions
BEGIN
    SELECT RAISE(ABORT, 'extractions are insert-only');
END;
