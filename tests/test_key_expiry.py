"""Key expiry (M14, ADR-0022). Time is passed in; no test waits."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from countersign import __main__ as cli
from countersign import operations as ops
from countersign.auth.principals import (
    DEFAULT_KEY_LIFETIME_DAYS,
    NAME,
    RECOVERY_ACTOR,
    AuthenticationError,
    LockoutRefused,
    RecoveryRefused,
    authenticate,
    get_api_key,
    issue_key,
    recover_admin_key,
    working_key_count,
)
from countersign.auth.sessions import current_session, sign_in
from countersign.config import Settings
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.db import DataError, list_audit
from countersign.db.connection import _migrations, connect
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.mcp.server import StartRefused, build_server
from countersign.web.app import create_app

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)


def stamp(at: datetime) -> str:
    return at.isoformat(timespec="microseconds")


def expired_key(db, principals, role):
    """A key of ``role``'s principal whose one-day life ended yesterday."""
    issued = datetime.now(UTC) - timedelta(days=2)
    return issue_key(
        db, principals[role].principal.id, actor="admin-1", lifetime_days=1, now=issued
    )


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


# An expired key stops working ---------------------------------------------------


def test_a_key_works_until_its_expiry_and_not_from_it(db, principals):
    """Covers: M14-REQ-02a"""
    reviewer = principals["reviewer"].principal
    issued = issue_key(db, reviewer.id, actor="admin-1", lifetime_days=30, now=NOW)
    last_moment = NOW + timedelta(days=30) - timedelta(microseconds=1)
    assert authenticate(db, issued.raw_key, now=last_moment).name == reviewer.name
    for late in (NOW + timedelta(days=30), NOW + timedelta(days=400)):
        with pytest.raises(AuthenticationError):
            authenticate(db, issued.raw_key, now=late)


def test_an_expired_key_fails_like_any_other_and_the_log_says_why(db, principals, caplog):
    """The caller learns nothing; the operator learns which key and why.

    Covers: M14-REQ-02a, ADR-0010"""
    issued = expired_key(db, principals, "reviewer")
    with caplog.at_level("WARNING", logger="countersign.auth"):
        with pytest.raises(AuthenticationError) as expired:
            authenticate(db, issued.raw_key)
        with pytest.raises(AuthenticationError) as unknown:
            authenticate(db, "cs_00000000_" + "x" * 43)
    assert str(expired.value) == str(unknown.value) == "invalid API key"
    first = caplog.records[0]
    assert (first.reason, first.key_prefix) == ("expired", issued.key.prefix)
    assert issued.raw_key not in caplog.text


def test_the_rest_api_refuses_an_expired_key_like_an_unknown_one(db, principals, tmp_path):
    """Covers: M14-REQ-02b, M9-REQ-01a"""
    issued = expired_key(db, principals, "auditor")
    app = create_app(Settings(db_path=tmp_path / "countersign.db"))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:

        def monitor(key):
            return client.get("/api/v1/monitor", headers={"Authorization": f"Bearer {key}"})

        assert monitor(principals["auditor"].raw_key).status_code == 200
        expired, unknown = monitor(issued.raw_key), monitor("cs_00000000_" + "x" * 43)
    assert expired.status_code == unknown.status_code == 401
    assert expired.json()["detail"] == unknown.json()["detail"]


def test_the_mcp_server_does_not_start_under_an_expired_key(db, principals):
    """Covers: M14-REQ-02b, M7-REQ-02b"""
    issued = expired_key(db, principals, "agent")
    path = db.execute("PRAGMA database_list").fetchone()["file"]
    with pytest.raises(StartRefused) as refused:
        build_server(
            db_path=path,
            raw_key=issued.raw_key,
            connectors=Connectors(mailbox=MockMailbox(), tickets=MockTicketSystem()),
            extractor=HeuristicExtractor(),
        )
    assert issued.raw_key not in str(refused.value)


def test_the_command_line_refuses_an_expired_administrator_key(db, principals, tmp_path, capsys):
    """Covers: M14-REQ-02b"""
    issued = expired_key(db, principals, "admin")
    settings = Settings(db_path=tmp_path / "countersign.db", admin_api_key=issued.raw_key)
    assert cli.main(["principals", "list"], settings=settings) == 2
    out, err = capsys.readouterr()
    assert out == "" and "invalid API key" in err
    assert issued.raw_key not in err


def test_the_dashboard_does_not_sign_in_an_expired_key(db, principals, tmp_path):
    """Covers: M14-REQ-02b, M8-REQ-01c"""
    issued = expired_key(db, principals, "reviewer")
    app = create_app(Settings(db_path=tmp_path / "countersign.db"))
    with TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False) as client:
        response = client.post("/sign-in", data={"key": issued.raw_key})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert db.execute("SELECT count(*) FROM web_sessions").fetchone()[0] == 0


def test_a_session_ends_when_its_key_expires(db, principals):
    """The session has hours left; the key under it does not.

    Covers: M14-REQ-02c, ADR-0015"""
    reviewer = principals["reviewer"].principal
    issued = issue_key(db, reviewer.id, actor="admin-1", lifetime_days=1, now=NOW)
    signed_in = NOW + timedelta(hours=23)
    token, session = sign_in(db, issued.raw_key, now=signed_in)
    expiry = NOW + timedelta(days=1)
    assert datetime.fromisoformat(session.expires_at) > expiry + timedelta(hours=1)
    assert current_session(db, token, now=expiry - timedelta(seconds=1)) is not None
    assert current_session(db, token, now=expiry) is None


# The lockout rule counts working keys --------------------------------------------


def test_an_expired_key_is_not_a_second_way_in(db, principals):
    """Before expiry existed, two unrevoked keys meant either could go.
    An expired one beside the last working key changes nothing.

    Covers: M14-REQ-04a, ADR-0017"""
    admin = principals["admin"]
    expired_key(db, principals, "admin")
    assert working_key_count(db, admin.principal.id) == 1
    with pytest.raises(LockoutRefused, match="last working key"):
        ops.revoke_key(db, admin.principal, admin.key.id, expected_version=admin.key.version)
    assert get_api_key(db, admin.key.id).revoked_at is None
    assert authenticate(db, admin.raw_key).name == admin.principal.name


def test_a_principal_can_revoke_its_own_expired_key(db, principals):
    """Tidying up takes no access away.

    Covers: M14-REQ-04b"""
    admin = principals["admin"]
    old = expired_key(db, principals, "admin")
    revoked = ops.revoke_key(db, admin.principal, old.key.id, expected_version=old.key.version)
    assert revoked.revoked_at is not None
    assert authenticate(db, admin.raw_key).name == admin.principal.name


def test_a_key_about_to_expire_still_counts_until_it_does(db, principals):
    """Covers: M14-REQ-04a"""
    admin = principals["admin"]
    short = issue_key(db, admin.principal.id, actor="admin-1", lifetime_days=1, now=NOW)
    during, after = NOW + timedelta(hours=1), NOW + timedelta(days=2)
    assert working_key_count(db, admin.principal.id, now=during) == 2
    assert working_key_count(db, admin.principal.id, now=after) == 1
    with pytest.raises(LockoutRefused):
        ops.revoke_key(
            db, admin.principal, admin.key.id, expected_version=admin.key.version, now=after
        )
    ops.revoke_key(
        db, admin.principal, short.key.id, expected_version=short.key.version, now=during
    )


# Expiry cannot lock an installation out for good ------------------------------------


def counts(db):
    return tuple(
        db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("api_keys", "audit_log", "principals")
    )


def test_recovery_is_refused_while_an_administrator_key_works(db, principals):
    """Covers: M14-REQ-05b, ADR-0022"""
    before = counts(db)
    with pytest.raises(RecoveryRefused, match="admin-1 still has a working key"):
        recover_admin_key(db, name="admin-1")
    assert counts(db) == before


def test_recovery_restores_an_administrator_once_every_admin_key_has_expired(db, principals):
    """Covers: M14-REQ-05a, M14-REQ-05d, ADR-0022"""
    admin = principals["admin"]
    later = datetime.now(UTC) + timedelta(days=91)
    with pytest.raises(AuthenticationError):
        authenticate(db, admin.raw_key, now=later)

    issued = recover_admin_key(db, name="admin-1", now=later)

    assert authenticate(db, issued.raw_key, now=later).name == "admin-1"
    assert issued.key.expires_at == stamp(later + timedelta(days=90))
    entries = list_audit(db, entity_type="api_key", entity_id=issued.key.id)
    assert [(e.action, e.actor) for e in entries] == [
        ("api_key.issued", RECOVERY_ACTOR),
        ("api_key.recovered", RECOVERY_ACTOR),
    ]
    assert entries[-1].detail == {"prefix": issued.key.prefix, "principal": "admin-1"}


def test_recovery_works_once_then_the_recovered_key_closes_it(db, principals):
    """Covers: M14-REQ-05b"""
    later = datetime.now(UTC) + timedelta(days=91)
    recover_admin_key(db, name="admin-1", now=later)
    with pytest.raises(RecoveryRefused, match="still has a working key"):
        recover_admin_key(db, name="admin-1", now=later)


@pytest.mark.parametrize("name", ["reviewer-1", "agent-1", "nobody", "", "admin-2"])
def test_recovery_issues_only_to_an_active_administrator(db, principals, name):
    """A reviewer, an unknown name and a deactivated administrator get the
    same refusal, and nothing is written.

    Covers: M14-REQ-05b"""
    admin = principals["admin"].principal
    second = ops.create_principal(db, admin, name="admin-2", role="admin")
    ops.deactivate_principal(db, admin, second.id, expected_version=second.version)
    later = datetime.now(UTC) + timedelta(days=91)
    before = counts(db)
    with pytest.raises(RecoveryRefused, match="only to an active administrator"):
        recover_admin_key(db, name=name, now=later)
    assert counts(db) == before


def test_a_revoked_or_deactivated_administrator_key_does_not_block_recovery(db, principals):
    """Only a key that works counts as someone able to act.

    Covers: M14-REQ-05a"""
    admin = principals["admin"].principal
    second = ops.create_principal(db, admin, name="admin-2", role="admin")
    issue_key(db, second.id, actor="admin-1", lifetime_days=365)
    ops.deactivate_principal(db, admin, second.id, expected_version=second.version)
    later = datetime.now(UTC) + timedelta(days=91)
    assert recover_admin_key(db, name="admin-1", now=later).principal.name == "admin-1"


def test_a_failed_recovery_leaves_no_key_behind(db, principals, monkeypatch):
    """The check, the key and its audit entry commit together or not at all.

    Covers: M14-REQ-05c, ADR-0004"""
    from countersign.auth import principals as module

    real = module.append_audit

    def fail_on_recovery(conn, **entry):
        if entry["action"] == "api_key.recovered":
            raise RuntimeError("disk full")
        return real(conn, **entry)

    monkeypatch.setattr(module, "append_audit", fail_on_recovery)
    later = datetime.now(UTC) + timedelta(days=91)
    before = counts(db)
    with pytest.raises(RuntimeError):
        recover_admin_key(db, name="admin-1", now=later)
    assert counts(db) == before


def test_no_principal_can_be_named_like_the_recovery_actor(db, principals):
    """Covers: M14-REQ-05d"""
    assert NAME.fullmatch(RECOVERY_ACTOR) is None
    with pytest.raises(DataError):
        ops.create_principal(
            db, principals["admin"].principal, name=RECOVERY_ACTOR, role="reviewer"
        )
