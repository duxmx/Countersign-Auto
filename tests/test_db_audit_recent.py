"""Reading the audit log newest first, a page at a time (M8-REQ-05a)."""

from __future__ import annotations

import pytest

from countersign.db import append_audit
from countersign.db import audit as audit_module
from countersign.db.audit import recent_audit


def fill(db, n=5):
    for i in range(1, n + 1):
        append_audit(db, actor="a", action=f"x.{i}", entity_type="request", entity_id=i % 2)


def test_entries_come_newest_first(db):
    """Covers: M8-REQ-05a"""
    fill(db)
    assert [e.action for e in recent_audit(db)] == ["x.5", "x.4", "x.3", "x.2", "x.1"]


def test_a_page_starts_below_the_last_entry_seen(db):
    """Covers: M8-REQ-05a"""
    fill(db)
    first = recent_audit(db, limit=2)
    second = recent_audit(db, before=first[-1].id, limit=2)
    third = recent_audit(db, before=second[-1].id, limit=2)
    assert [e.action for e in first + second + third] == ["x.5", "x.4", "x.3", "x.2", "x.1"]
    assert recent_audit(db, before=third[-1].id) == []


def test_one_records_history_only(db):
    """Covers: M8-REQ-05a"""
    fill(db)
    odd = recent_audit(db, entity_type="request", entity_id=1)
    assert [e.action for e in odd] == ["x.5", "x.3", "x.1"]
    assert recent_audit(db, entity_type="action", entity_id=1) == []


def test_a_half_given_entity_is_refused(db):
    """Covers: M8-REQ-05a"""
    with pytest.raises(ValueError, match="both"):
        recent_audit(db, entity_type="request")


@pytest.mark.parametrize(
    ("sql", "params", "uses"),
    [
        (audit_module.RECENT_SQL, (10, 5), "INTEGER PRIMARY KEY"),
        (audit_module.RECENT_FOR_ENTITY_SQL, ("request", 1, 10, 5), "ix_audit_entity"),
    ],
)
def test_each_page_walks_an_index_without_sorting(db, sql, params, uses):
    """Covers: M8-REQ-05a, JD-R4"""
    plan = " | ".join(r["detail"] for r in db.execute(f"EXPLAIN QUERY PLAN {sql}", params))
    assert uses in plan
    assert "TEMP B-TREE" not in plan
