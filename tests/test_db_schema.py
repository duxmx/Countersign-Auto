import sqlite3

import pytest

from countersign.db import SchemaTooNewError, connect, migrate, schema_version
from countersign.db.connection import transaction

M1_TABLES = {"vendor_requests", "proposed_actions", "audit_log"}
M1_INDEXES = {"ix_actions_queue", "ix_actions_request", "ix_audit_entity"}
M1_TRIGGERS = {"audit_log_no_update", "audit_log_no_delete"}


def _names(conn, kind):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))
    return {r["name"] for r in rows}


def test_empty_database_gets_current_schema(db):
    """Covers: M1-REQ-01a"""
    assert M1_TABLES <= _names(db, "table")
    assert M1_INDEXES <= _names(db, "index")
    assert M1_TRIGGERS <= _names(db, "trigger")
    assert db.execute("PRAGMA user_version").fetchone()[0] == schema_version()


def test_migrate_twice_changes_nothing(db):
    """Covers: M1-REQ-01b"""
    before = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert migrate(db) == schema_version()
    after = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]


def test_reopening_a_database_keeps_its_data(tmp_path):
    """Covers: M1-REQ-01b"""
    path = tmp_path / "countersign.db"
    conn = connect(path)
    conn.execute(
        "INSERT INTO audit_log (occurred_at, actor, action, entity_type, entity_id)"
        " VALUES ('t', 'tester', 'probe', 'none', 0)"
    )
    conn.close()
    conn = connect(path)
    assert conn.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 1
    conn.close()


def test_newer_schema_is_refused(tmp_path):
    """A database migrated by newer code is refused, not guessed at.

    Covers: M1-REQ-01c
    """
    path = tmp_path / "countersign.db"
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {schema_version() + 1}")
    raw.close()
    with pytest.raises(SchemaTooNewError) as caught:
        connect(path)
    assert caught.value.found == schema_version() + 1


def test_connection_enforces_foreign_keys_and_wal(db):
    """Covers: M1-REQ-01d"""
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.execute(
            "INSERT INTO proposed_actions (request_id, kind, payload, proposed_by,"
            " created_at, updated_at) VALUES (999, 'k', '{}', 'agent', 't', 't')"
        )


def test_sqlite_supports_returning():
    """The data layer uses RETURNING, added in SQLite 3.35.

    Fails clearly on an old SQLite build instead of with a syntax error later.
    Covers: M1-REQ-01
    """
    assert sqlite3.sqlite_version_info >= (3, 35, 0)


def test_transaction_rolls_back_on_error(db):
    """Covers: M1-REQ-04d"""
    with pytest.raises(RuntimeError), transaction(db):
        db.execute(
            "INSERT INTO audit_log (occurred_at, actor, action, entity_type, entity_id)"
            " VALUES ('t', 'tester', 'probe', 'none', 0)"
        )
        raise RuntimeError("boom")
    assert db.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 0
    assert not db.in_transaction


def test_nested_transaction_joins_the_outer_one(db):
    """An inner block's work is undone when the outer block fails.

    Covers: M1-REQ-04d
    """
    with pytest.raises(RuntimeError), transaction(db):
        with transaction(db):
            db.execute(
                "INSERT INTO audit_log (occurred_at, actor, action, entity_type, entity_id)"
                " VALUES ('t', 'tester', 'probe', 'none', 0)"
            )
        raise RuntimeError("boom")
    assert db.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 0


def test_failed_migration_leaves_the_previous_version(db, monkeypatch):
    """A migration that fails halfway applies none of its statements.

    Covers: M1-REQ-01c
    """
    from countersign.db import connection

    good = connection._migrations()
    broken = (len(good) + 1, "CREATE TABLE half_done (id INTEGER);\nNOT VALID SQL;")
    monkeypatch.setattr(connection, "_migrations", lambda: [*good, broken])
    with pytest.raises(sqlite3.OperationalError):
        migrate(db)
    assert db.execute("PRAGMA user_version").fetchone()[0] == len(good)
    assert "half_done" not in _names(db, "table")
    assert not db.in_transaction
