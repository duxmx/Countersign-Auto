"""Rows that are never deleted cannot be replaced either (migration 0010).

SQLite skips delete triggers when a REPLACE removes the old row, unless
``recursive_triggers`` is on, so refusing DELETE was not enough.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from countersign.db import connect, schema_version
from countersign.db.connection import _migrations

TENANT, ACCOUNT, OTHER_ACCOUNT = "a" * 36, "b" * 36, "c" * 36

SEED = f"""
INSERT INTO principals (id, name, role, created_at, updated_at) VALUES
    (1, 'agent', 'agent', 't', 't'), (2, 'ann', 'reviewer', 't', 't'),
    (3, 'bob', 'reviewer', 't', 't'), (4, 'not linked', 'reviewer', 't', 't');
INSERT INTO vendor_requests (id, source_message_id, sender, subject, body, received_at,
    created_at, updated_at) VALUES (1, 'm', 's', 's', 'b', 't', 't', 't');
INSERT INTO audit_log (id, occurred_at, actor, action, entity_type, entity_id)
    VALUES (1, 't', 'agent', 'x', 'request', 1);
INSERT INTO extractions (id, request_id, extractor, facts, created_by, created_at)
    VALUES (1, 1, 'heuristic', '{{}}', 'agent', 't');
INSERT INTO assessments (id, request_id, extraction_id, policy_version, score, tier,
    assessment, questionnaire, created_by, created_at)
    VALUES (1, 1, 1, '1', 9, 'HIGH', '{{}}', '{{}}', 'agent', 't');
INSERT INTO proposed_actions (id, request_id, kind, payload, proposed_by, created_at, updated_at)
    VALUES (1, 1, 'k', '{{}}', 'agent', 't', 't'), (2, 1, 'k', '{{}}', 'agent', 't', 't');
INSERT INTO principal_identities (id, principal_id, tenant_id, object_id, username,
    linked_at, linked_by) VALUES
    (1, 2, '{TENANT}', '{ACCOUNT}', 'ann', 't', 'admin'),
    (2, 3, '{TENANT}', '{OTHER_ACCOUNT}', 'bob', 't', 'admin');
"""

LINK = (
    "INSERT OR REPLACE INTO principal_identities"
    " (id, principal_id, tenant_id, object_id, username, linked_at, linked_by)"
)

# (table, statement that would remove a row without a DELETE)
REPLACEMENTS = {
    "audit entry": (
        "audit_log",
        (
            "INSERT OR REPLACE INTO audit_log (id, occurred_at, actor, action, entity_type,"
            " entity_id) VALUES (1, 't', 'someone else', 'x', 'request', 1)"
        ),
    ),
    "extraction": (
        "extractions",
        (
            "INSERT OR REPLACE INTO extractions (id, request_id, extractor, facts, created_by,"
            " created_at) VALUES (1, 1, 'llm', '{}', 'someone else', 't')"
        ),
    ),
    "assessment": (
        "assessments",
        (
            "INSERT OR REPLACE INTO assessments (id, request_id, extraction_id, policy_version,"
            " score, tier, assessment, questionnaire, created_by, created_at)"
            " VALUES (1, 1, 1, '1', 0, 'LOW', '{}', '{}', 'someone else', 't')"
        ),
    ),
    "action, already approved": (
        "proposed_actions",
        (
            "INSERT OR REPLACE INTO proposed_actions (id, request_id, kind, payload, status,"
            " proposed_by, decided_by, decided_at, created_at, updated_at)"
            " VALUES (1, 1, 'other', '{}', 'approved', 'agent', 'ann', 't', 't', 't')"
        ),
    ),
    "action, by moving another onto it": (
        "proposed_actions",
        "UPDATE OR REPLACE proposed_actions SET id = 2 WHERE id = 1",
    ),
    "installation": (
        "installation",
        "INSERT OR REPLACE INTO installation VALUES (1, '000000000000', 1)",
    ),
    "link, by id": (
        "principal_identities",
        f"{LINK} VALUES (1, 2, '{TENANT}', '{'d' * 36}', 'eve', 't', 'eve')",
    ),
    "link, by account": (
        "principal_identities",
        f"{LINK} VALUES (9, 4, '{TENANT}', '{ACCOUNT}', 'eve', 't', 'eve')",
    ),
    "link, by principal": (
        "principal_identities",
        f"{LINK} VALUES (9, 2, '{TENANT}', '{'d' * 36}', 'eve', 't', 'eve')",
    ),
    "link, by moving another onto it": (
        "principal_identities",
        "UPDATE OR REPLACE principal_identities SET id = 2 WHERE id = 1",
    ),
}


# SQLite's other names for an INTEGER PRIMARY KEY. A trigger on UPDATE OF id
# does not fire for them.
ALIASES = ("rowid", "_rowid_", "oid")
REPLACEMENTS |= {
    f"{table}, moved by {alias}": (table, f"UPDATE OR REPLACE {table} SET {alias} = 2 WHERE id = 1")
    for table in ("proposed_actions", "principal_identities")
    for alias in ALIASES
}
REPLACEMENTS |= {
    f"audit entry, inserted by {alias}": (
        "audit_log",
        (
            f"INSERT OR REPLACE INTO audit_log ({alias}, occurred_at, actor, action, entity_type,"
            " entity_id) VALUES (1, 't', 'someone else', 'x', 'request', 1)"
        ),
    )
    for alias in ALIASES
}


def _rows(conn, table):
    return [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]


@pytest.mark.parametrize(("table", "sql"), REPLACEMENTS.values(), ids=REPLACEMENTS.keys())
def test_a_permanent_row_cannot_be_replaced(db, table, sql):
    """Covers: ADR-0004, ADR-0011, ADR-0012, ADR-0020"""
    db.executescript(SEED)
    before = _rows(db, table)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)
    assert _rows(db, table) == before


def test_every_table_that_refuses_delete_is_covered(db):
    """A later table that refuses DELETE must be added here too.

    Covers: ADR-0004
    """
    triggers = [
        (r["tbl_name"], r["sql"])
        for r in db.execute("SELECT tbl_name, sql FROM sqlite_master WHERE type = 'trigger'")
    ]
    permanent = {t for t, sql in triggers if re.search(r"BEFORE\s+DELETE\s+ON", sql)}
    assert permanent == {table for table, _ in REPLACEMENTS.values()}


def test_an_existing_database_is_protected_and_keeps_its_rows(tmp_path):
    """A database at version 9 upgrades in place, and can still be added to.

    Covers: ADR-0004
    """
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, sql in _migrations()[:9]:
        raw.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.executescript(SEED)
    tables = sorted({table for table, _ in REPLACEMENTS.values()})
    before = {table: _rows(raw, table) for table in tables}
    raw.close()

    conn = connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == schema_version() >= 10
        assert {table: _rows(conn, table) for table in tables} == before
        for _, sql in REPLACEMENTS.values():
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql)
        added = conn.execute(
            "INSERT INTO audit_log (occurred_at, actor, action, entity_type, entity_id)"
            " VALUES ('t', 'agent', 'y', 'request', 1) RETURNING id"
        ).fetchone()[0]
        assert added == 2
    finally:
        conn.close()
