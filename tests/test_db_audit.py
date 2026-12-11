import sqlite3

import pytest

from countersign.db import append_audit, list_audit


def _seed(db):
    first = append_audit(db, actor="agent", action="ingest", entity_type="request", entity_id=1)
    append_audit(db, actor="agent", action="propose", entity_type="action", entity_id=7)
    append_audit(
        db,
        actor="reviewer",
        action="status",
        entity_type="request",
        entity_id=1,
        detail={"to": "closed"},
    )
    return first


def test_audit_entries_are_listed_oldest_first(db):
    """Covers: M1-REQ-04c"""
    _seed(db)
    assert [e.action for e in list_audit(db)] == ["ingest", "propose", "status"]


def test_audit_can_be_filtered_to_one_record(db):
    """Covers: M1-REQ-04c"""
    _seed(db)
    history = list_audit(db, entity_type="request", entity_id=1)
    assert [e.action for e in history] == ["ingest", "status"]
    assert history[1].detail == {"to": "closed"}


def test_audit_filter_needs_both_parts(db):
    """Covers: M1-REQ-04c"""
    with pytest.raises(ValueError):
        list_audit(db, entity_type="request")


def test_audit_update_is_rejected(db):
    """Even raw SQL cannot rewrite history.

    Covers: M1-REQ-04a, ADR-0004
    """
    entry = _seed(db)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE audit_log SET actor = 'someone else' WHERE id = ?", (entry.id,))
    assert list_audit(db)[0].actor == "agent"


def test_audit_delete_is_rejected(db):
    """Covers: M1-REQ-04b, ADR-0004"""
    _seed(db)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM audit_log")
    assert len(list_audit(db)) == 3


def test_audit_rejects_an_empty_actor(db):
    """Every entry names who acted.

    Covers: M1-REQ-04c
    """
    with pytest.raises(sqlite3.IntegrityError):
        append_audit(db, actor="", action="ingest", entity_type="request", entity_id=1)
