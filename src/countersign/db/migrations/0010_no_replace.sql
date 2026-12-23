-- Migration 0010: rows that are never removed cannot be replaced either
-- (ADR-0004).
--
-- INSERT OR REPLACE and UPDATE OR REPLACE remove the row they collide with
-- without firing its delete trigger, unless recursive_triggers is on. That is
-- a setting of the connection, so the schema cannot rely on it. These
-- triggers cover every table that already refuses DELETE.

CREATE TRIGGER audit_log_no_replace BEFORE INSERT ON audit_log
WHEN EXISTS (SELECT 1 FROM audit_log WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER extractions_no_replace BEFORE INSERT ON extractions
WHEN EXISTS (SELECT 1 FROM extractions WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'extractions are insert-only');
END;

CREATE TRIGGER assessments_no_replace BEFORE INSERT ON assessments
WHEN EXISTS (SELECT 1 FROM assessments WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'assessments are insert-only');
END;

CREATE TRIGGER proposed_actions_no_replace BEFORE INSERT ON proposed_actions
WHEN EXISTS (SELECT 1 FROM proposed_actions WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'proposed_actions: rows are never deleted');
END;

CREATE TRIGGER installation_never_replaced BEFORE INSERT ON installation
WHEN EXISTS (SELECT 1 FROM installation)
BEGIN
    SELECT RAISE(ABORT, 'the installation id never changes');
END;

-- A new link can also collide with a live one through the two unique indexes.
CREATE TRIGGER principal_identities_never_replaced BEFORE INSERT ON principal_identities
WHEN EXISTS (
    SELECT 1 FROM principal_identities
    WHERE id = NEW.id
       OR (unlinked_at IS NULL AND NEW.unlinked_at IS NULL
           AND (principal_id = NEW.principal_id
                OR (tenant_id = NEW.tenant_id AND object_id = NEW.object_id)))
)
BEGIN
    SELECT RAISE(ABORT, 'a link is ended, never deleted');
END;

-- These two tables allow some updates, so a row could be moved onto another
-- row's id. The other tables above refuse every update.
-- Not UPDATE OF id: that does not fire when the column is called rowid,
-- _rowid_ or oid.
CREATE TRIGGER proposed_actions_id_is_fixed BEFORE UPDATE ON proposed_actions
WHEN NEW.id IS NOT OLD.id
BEGIN
    SELECT RAISE(ABORT, 'proposed_actions: rows are never deleted');
END;

CREATE TRIGGER principal_identities_id_is_fixed BEFORE UPDATE ON principal_identities
WHEN NEW.id IS NOT OLD.id
BEGIN
    SELECT RAISE(ABORT, 'a link is ended, never deleted');
END;
