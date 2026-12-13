"""Dashboard sessions: server-side, bound to a key, re-checked on every use
(M8-REQ-01, ADR-0015)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from countersign.auth.principals import AuthenticationError, deactivate_principal, revoke_key
from countersign.auth.sessions import SESSION_TTL, current_session, sign_in, sign_out
from countersign.db import ConflictError, list_audit


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"]


def test_signing_in_starts_a_session_for_the_keys_holder(db, reviewer):
    """Covers: M8-REQ-01a"""
    token, session = sign_in(db, reviewer.raw_key)
    found = current_session(db, token)
    assert found == session
    assert found.principal.name == reviewer.principal.name
    assert found.api_key_id == reviewer.key.id


def test_only_the_tokens_hash_is_stored(db, reviewer):
    """Covers: M8-REQ-01a, ADR-0015"""
    token, session = sign_in(db, reviewer.raw_key)
    dump = "\n".join(db.iterdump())
    assert token not in dump
    assert reviewer.raw_key not in dump
    assert session.csrf_token in dump  # the CSRF token is not a credential


def test_each_sign_in_gets_its_own_token(db, reviewer):
    """Covers: M8-REQ-01a"""
    first, _ = sign_in(db, reviewer.raw_key)
    second, _ = sign_in(db, reviewer.raw_key)
    assert first != second


def test_a_bad_key_starts_nothing(db, reviewer):
    """Covers: M8-REQ-01a, M8-REQ-01c"""
    with pytest.raises(AuthenticationError):
        sign_in(db, reviewer.raw_key + "x")
    assert db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0] == 0


@pytest.mark.parametrize("token", [None, "", "not-a-token"])
def test_no_token_or_an_unknown_one_finds_no_session(db, token):
    """Covers: M8-REQ-01b"""
    assert current_session(db, token) is None


def test_a_revoked_key_ends_its_sessions_at_once(db, principals, reviewer):
    """Covers: M8-REQ-01b, ADR-0010"""
    token, _ = sign_in(db, reviewer.raw_key)
    revoke_key(db, reviewer.key.id, expected_version=reviewer.key.version, actor="admin-1")
    assert current_session(db, token) is None


def test_a_deactivated_principal_loses_its_sessions_at_once(db, reviewer):
    """Covers: M8-REQ-01b"""
    token, _ = sign_in(db, reviewer.raw_key)
    deactivate_principal(
        db, reviewer.principal.id, expected_version=reviewer.principal.version, actor="admin-1"
    )
    assert current_session(db, token) is None


def test_a_session_expires(db, reviewer):
    """Covers: M8-REQ-01b"""
    start = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    token, _ = sign_in(db, reviewer.raw_key, now=start)
    assert current_session(db, token, now=start + SESSION_TTL - timedelta(seconds=1))
    assert current_session(db, token, now=start + SESSION_TTL) is None


def test_signing_out_ends_the_session_once(db, reviewer):
    """Covers: M8-REQ-01b, ADR-0003"""
    token, session = sign_in(db, reviewer.raw_key)
    sign_out(db, session)
    assert current_session(db, token) is None
    with pytest.raises(ConflictError):
        sign_out(db, session)


def test_signing_in_and_out_are_audited(db, reviewer):
    """Covers: M8-REQ-01c, ADR-0004"""
    _, session = sign_in(db, reviewer.raw_key)
    sign_out(db, session)
    entries = list_audit(db, entity_type="web_session", entity_id=session.id)
    assert [(e.action, e.actor) for e in entries] == [
        ("session.start", reviewer.principal.name),
        ("session.end", reviewer.principal.name),
    ]
    assert reviewer.raw_key not in str([e.detail for e in entries])


@pytest.mark.parametrize(
    "change",
    [
        "csrf_token = 'x' || csrf_token",
        "expires_at = '9999-12-31'",
        "principal_id = principal_id + 1",
        "token_hash = upper(token_hash)",
    ],
)
def test_the_database_lets_a_session_only_end(db, reviewer, change):
    """Even raw SQL cannot extend or move a session.

    Covers: ADR-0015
    """
    _, session = sign_in(db, reviewer.raw_key)
    with pytest.raises(sqlite3.IntegrityError, match="only be ended"):
        db.execute(f"UPDATE web_sessions SET {change} WHERE id = ?", (session.id,))


def test_an_ended_session_cannot_be_reopened(db, reviewer):
    """Covers: ADR-0015"""
    _, session = sign_in(db, reviewer.raw_key)
    sign_out(db, session)
    with pytest.raises(sqlite3.IntegrityError, match="only be ended"):
        db.execute("UPDATE web_sessions SET ended_at = NULL WHERE id = ?", (session.id,))
