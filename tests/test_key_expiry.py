"""Key expiry (M14, ADR-0022). Time is passed in; no test waits."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from countersign.auth.principals import (
    DEFAULT_KEY_LIFETIME_DAYS,
    issue_key,
)
from countersign.db import DataError, list_audit
from countersign.db.connection import _migrations, connect

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)


def stamp(at: datetime) -> str:
    return at.isoformat(timespec="microseconds")


def test_a_key_expires_ninety_days_after_it_is_issued(db, principals):
    """Covers: M14-REQ-01a"""
    reviewer = principals["reviewer"].principal
    issued = issue_key(db, reviewer.id, actor="admin-1", now=NOW)
    assert DEFAULT_KEY_LIFETIME_DAYS == 90
    assert issued.key.expires_at == stamp(NOW + timedelta(days=90))
    assert issued.key.created_at == stamp(NOW)


def test_the_issuer_can_choose_a_shorter_or_longer_life(db, principals):
    """Covers: M14-REQ-01a"""
    reviewer = principals["reviewer"].principal
    for days in (1, 365):
        issued = issue_key(db, reviewer.id, actor="admin-1", lifetime_days=days, now=NOW)
        assert issued.key.expires_at == stamp(NOW + timedelta(days=days))


@pytest.mark.parametrize("days", [0, -1, 366, 10_000, 1.5, "90", None, True])
def test_a_life_outside_one_day_to_a_year_is_refused_and_writes_nothing(db, principals, days):
    """No everlasting key, by a large number or any other way.

    Covers: M14-REQ-01a"""
    reviewer = principals["reviewer"].principal
    before = db.execute("SELECT count(*) FROM api_keys").fetchone()[0]
    with pytest.raises(DataError, match="1 to 365 days"):
        issue_key(db, reviewer.id, actor="admin-1", lifetime_days=days, now=NOW)
    assert db.execute("SELECT count(*) FROM api_keys").fetchone()[0] == before


def test_the_database_refuses_a_key_with_no_expiry(db, principals):
    """Covers: M14-REQ-01b"""
    reviewer = principals["reviewer"].principal
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        db.execute(
            "INSERT INTO api_keys (principal_id, prefix, key_hash, created_at, updated_at)"
            " VALUES (?, 'abcdef12', ?, 't', 't')",
            (reviewer.id, "0" * 64),
        )


@pytest.mark.parametrize("value", ["9999-01-01T00:00:00.000000+00:00", None])
def test_the_database_refuses_any_change_to_an_expiry(db, principals, value):
    """Even raw SQL cannot extend a key or make it everlasting.

    Covers: M14-REQ-01c"""
    key = principals["reviewer"].key
    with pytest.raises(sqlite3.IntegrityError, match="expiry cannot change"):
        db.execute("UPDATE api_keys SET expires_at = ? WHERE id = ?", (value, key.id))
    row = db.execute("SELECT expires_at FROM api_keys WHERE id = ?", (key.id,)).fetchone()
    assert row["expires_at"] == key.expires_at


def test_the_audit_entry_for_an_issued_key_records_its_expiry(db, principals):
    """Covers: M14-REQ-03c, ADR-0004"""
    reviewer = principals["reviewer"].principal
    issued = issue_key(db, reviewer.id, actor="admin-1", now=NOW)
    entry = list_audit(db, entity_type="api_key", entity_id=issued.key.id)[-1]
    assert entry.action == "api_key.issued"
    assert entry.detail["expires_at"] == issued.key.expires_at


def test_keys_from_before_the_upgrade_get_ninety_days_from_the_upgrade(tmp_path):
    """An old installation must not lose every key in the upgrade, and no
    key is left without an expiry.

    Covers: M14-REQ-01d"""
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, sql in _migrations()[:8]:
        raw.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO principals (id, name, role, created_at, updated_at)"
        " VALUES (1, 'admin', 'admin', 't', 't')"
    )
    old = "2020-01-01T00:00:00.000000+00:00"
    raw.execute(
        "INSERT INTO api_keys (id, principal_id, prefix, key_hash, created_at, updated_at)"
        " VALUES (1, 1, 'abcdef12', ?, ?, ?)",
        ("0" * 64, old, old),
    )
    raw.execute(
        "INSERT INTO web_sessions (principal_id, api_key_id, token_hash, csrf_token,"
        " created_at, expires_at) VALUES (1, 1, ?, ?, 't', 'u')",
        ("1" * 64, "c" * 32),
    )
    raw.close()

    before = datetime.now(UTC)
    conn = connect(path)
    after = datetime.now(UTC)
    try:
        row = conn.execute("SELECT * FROM api_keys WHERE id = 1").fetchone()
        # The rebuilt table keeps every key, and what points at one still does.
        assert (row["prefix"], row["created_at"], row["version"]) == ("abcdef12", old, 1)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        session = conn.execute(
            "SELECT k.prefix FROM web_sessions AS s JOIN api_keys AS k ON k.id = s.api_key_id"
        ).fetchone()
        assert session["prefix"] == "abcdef12"
        indexes = {r["name"] for r in conn.execute("PRAGMA index_list('api_keys')")}
        assert "ix_api_keys_principal" in indexes
    finally:
        conn.close()
    expires = row["expires_at"]
    # The application's own format, so it compares as text with its stamps.
    assert len(expires) == len(stamp(NOW))
    at = datetime.fromisoformat(expires)
    slack = timedelta(seconds=1)
    assert before + timedelta(days=90) - slack <= at <= after + timedelta(days=90) + slack
