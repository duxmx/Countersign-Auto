import sqlite3

import pytest

from countersign.db import schema_version


def _principal(db, name="alice", role="reviewer"):
    return db.execute(
        "INSERT INTO principals (name, role, created_at, updated_at)"
        " VALUES (?, ?, 't', 't') RETURNING id",
        (name, role),
    ).fetchone()["id"]


def test_migration_0002_is_applied(db):
    """Covers: M2-REQ-01"""
    assert schema_version() >= 2
    tables = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"principals", "api_keys"} <= tables


def test_unknown_role_is_refused_by_the_database(db):
    """Covers: M2-REQ-03c"""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _principal(db, role="superuser")


def test_principal_names_are_unique(db):
    """Covers: M2-REQ-01c"""
    _principal(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _principal(db, role="auditor")


@pytest.mark.parametrize(("column", "value"), [("name", "mallory"), ("role", "admin")])
def test_principal_name_and_role_cannot_change(db, column, value):
    """Even raw SQL cannot rename a principal or change its role.

    Covers: M2-REQ-01c, ADR-0010
    """
    pid = _principal(db)
    with pytest.raises(sqlite3.IntegrityError, match="cannot change"):
        db.execute(
            f"UPDATE principals SET {column} = ?, version = version + 1"
            " WHERE id = ? AND version = 1",
            (value, pid),
        )


def test_principal_can_still_be_deactivated(db):
    """The identity trigger blocks only name and role.

    Covers: M2-REQ-06c
    """
    pid = _principal(db)
    db.execute(
        "UPDATE principals SET active = 0, version = version + 1 WHERE id = ? AND version = 1",
        (pid,),
    )
    assert db.execute("SELECT active FROM principals WHERE id = ?", (pid,)).fetchone()[0] == 0
