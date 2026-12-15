"""Ticket keys unique across databases (ADR-0011).

Action ids restart at 1 in every database, so a key made from the id alone
repeated: two databases filing into one ServiceNow instance would find each
other's tickets instead of filing their own.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from countersign.db import connect, ticket_key
from countersign.db.connection import _migrations

KEY = re.compile(r"countersign-[0-9a-f]{12}-action-7")


def test_each_database_gets_its_own_key_for_the_same_action(tmp_path):
    """Covers: ADR-0011"""
    first, second = connect(tmp_path / "a.db"), connect(tmp_path / "b.db")
    try:
        a, b = ticket_key(first, 7), ticket_key(second, 7)
    finally:
        first.close()
        second.close()
    assert KEY.fullmatch(a) and KEY.fullmatch(b)
    assert a != b


def test_a_database_keeps_its_key_when_reopened(tmp_path):
    """A retry after a restart, or from a restored backup, must find the
    ticket it filed.

    Covers: ADR-0011
    """
    conn = connect(tmp_path / "a.db")
    before = ticket_key(conn, 7)
    conn.close()
    conn = connect(tmp_path / "a.db")
    try:
        assert ticket_key(conn, 7) == before
    finally:
        conn.close()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE installation SET install_id = '000000000000'",
        "DELETE FROM installation",
        "INSERT INTO installation VALUES (2, '000000000000', 1)",
    ],
    ids=["update", "delete", "second-row"],
)
def test_the_database_id_never_changes(db, sql):
    """Covers: ADR-0011"""
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)


def test_an_action_from_before_the_upgrade_keeps_the_key_it_filed_under(tmp_path):
    """An action in flight during the upgrade may already have filed under
    the old key; a new key would miss that ticket and file a second.

    Covers: ADR-0011
    """
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, sql in _migrations()[:6]:
        raw.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO vendor_requests (id, source_message_id, sender, subject, body,"
        " received_at, created_at, updated_at) VALUES (1, '<m>', 's', 's', 'b', 't', 't', 't')"
    )
    for action_id in (1, 2):
        raw.execute(
            "INSERT INTO proposed_actions (id, request_id, kind, payload, status, proposed_by,"
            " version, created_at, updated_at)"
            " VALUES (?, 1, 'create_ticket', '{}', 'pending', 'agent', 1, 'c', 'u')",
            (action_id,),
        )
    raw.close()

    conn = connect(path)
    try:
        assert ticket_key(conn, 1) == "countersign-action-1"
        assert ticket_key(conn, 2) == "countersign-action-2"
        assert re.fullmatch(r"countersign-[0-9a-f]{12}-action-3", ticket_key(conn, 3))
    finally:
        conn.close()


def test_a_new_database_uses_the_new_key_from_its_first_action(db):
    """Covers: ADR-0011"""
    assert re.fullmatch(r"countersign-[0-9a-f]{12}-action-1", ticket_key(db, 1))
