-- Migration 0007: this database's own identity (ADR-0011). A ticket's
-- idempotency key is searched for in the ticket system, so it must be unique
-- across every Countersign database that files into one instance; action ids
-- restart at 1 in each, so keys also carry a random id made once, here.
-- Actions that existed before this migration keep the key they may already
-- have filed under, so a retry of one in flight still finds its ticket.

CREATE TABLE installation (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    install_id         TEXT    NOT NULL
                       CHECK (length(install_id) = 12 AND install_id NOT GLOB '*[^0-9a-f]*'),
    first_keyed_action INTEGER NOT NULL CHECK (first_keyed_action >= 1)
);

INSERT INTO installation (id, install_id, first_keyed_action)
VALUES (1, lower(hex(randomblob(6))), (SELECT coalesce(max(id), 0) + 1 FROM proposed_actions));

CREATE TRIGGER installation_never_changes BEFORE UPDATE ON installation
BEGIN
    SELECT RAISE(ABORT, 'the installation id never changes');
END;

CREATE TRIGGER installation_never_removed BEFORE DELETE ON installation
BEGIN
    SELECT RAISE(ABORT, 'the installation id never changes');
END;
