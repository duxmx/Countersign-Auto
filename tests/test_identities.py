"""Microsoft accounts linked to principals, enrolment codes and sign-in
attempts: the data layer of single sign-on (M13, ADR-0020)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from countersign.auth import Role
from countersign.auth.identities import (
    ATTEMPT_TTL,
    CODE_TRIES,
    ENROLMENT_TTL,
    EnrolmentRefused,
    IdentityRefused,
    count_code_try,
    current_attempt,
    end_attempt,
    find_link,
    hold_account,
    issue_enrolment_code,
    link_identity,
    link_of,
    mark_returned,
    normalise_code,
    redeem_enrolment_code,
    start_attempt,
    unlink_identity,
)
from countersign.auth.principals import create_principal, deactivate_principal
from countersign.auth.sessions import current_session, sign_in_with_identity
from countersign.db import ConflictError, list_audit

TENANT = "11111111-2222-3333-4444-555555555555"
ALICE = "aaaaaaaa-0000-0000-0000-000000000001"
BOB = "bbbbbbbb-0000-0000-0000-000000000002"
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def _audit(db, entity_type):
    return [e for e in list_audit(db) if e.entity_type == entity_type]


def _account(object_id: str = ALICE, username: str = "alice@example.test") -> dict[str, str]:
    return {"tenant_id": TENANT, "object_id": object_id, "username": username}


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


@pytest.fixture
def auditor(principals):
    return principals["auditor"].principal


def _link(db, principal, object_id=ALICE):
    return link_identity(db, principal.id, **_account(object_id), actor="admin-1")


# Links --------------------------------------------------------------------------


def test_an_account_is_found_by_tenant_and_object_id(db, reviewer):
    """Covers: M13-REQ-04a"""
    linked = _link(db, reviewer)
    assert find_link(db, TENANT, ALICE) == linked
    assert link_of(db, reviewer.id) == linked
    assert find_link(db, TENANT, BOB) is None


def test_the_user_name_never_finds_an_account(db, reviewer):
    """A user name can be changed or handed to someone else, so a link is
    never looked up by it.

    Covers: M13-REQ-04a
    """
    _link(db, reviewer)
    assert find_link(db, TENANT, "alice@example.test") is None


def test_one_account_reaches_one_principal(db, reviewer, auditor):
    """Covers: M13-REQ-04d, ADR-0001"""
    _link(db, reviewer)
    with pytest.raises(IdentityRefused, match="already linked to a principal"):
        _link(db, auditor)


def test_one_principal_has_one_account(db, reviewer):
    """Covers: M13-REQ-04d"""
    _link(db, reviewer)
    with pytest.raises(IdentityRefused, match="already linked to a Microsoft account"):
        _link(db, reviewer, BOB)


@pytest.mark.parametrize(
    ("other_principal", "object_id"),
    [(True, ALICE), (False, BOB)],
    ids=["same-account", "same-principal"],
)
def test_the_database_holds_one_live_link_each_way(
    db, reviewer, auditor, other_principal, object_id
):
    """The code checks first; the database is the floor under it.

    Covers: M13-REQ-04d
    """
    _link(db, reviewer)
    target = auditor if other_principal else reviewer
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO principal_identities"
            " (principal_id, tenant_id, object_id, username, linked_at, linked_by)"
            " VALUES (?, ?, ?, 'x', 't', 'admin-1')",
            (target.id, TENANT, object_id),
        )


def test_an_agent_cannot_be_linked(db, principals):
    """Covers: M13-REQ-04e"""
    agent = principals["agent"].principal
    with pytest.raises(IdentityRefused, match="agent"):
        _link(db, agent)
    with pytest.raises(sqlite3.IntegrityError, match="agent"):
        db.execute(
            "INSERT INTO principal_identities"
            " (principal_id, tenant_id, object_id, username, linked_at, linked_by)"
            " VALUES (?, ?, ?, 'x', 't', 'admin-1')",
            (agent.id, TENANT, ALICE),
        )


@pytest.mark.parametrize("role", [Role.REVIEWER, Role.AUDITOR, Role.ADMIN])
def test_people_can_be_linked(db, principals, role):
    """Covers: M13-REQ-04e"""
    person = create_principal(db, name=f"new-{role.value}", role=role, actor="admin-1")
    assert _link(db, person).principal_id == person.id


def test_a_deactivated_principal_cannot_be_linked(db, reviewer):
    """Covers: M13-REQ-04b"""
    deactivate_principal(db, reviewer.id, expected_version=reviewer.version, actor="admin-1")
    with pytest.raises(IdentityRefused, match="deactivated"):
        _link(db, reviewer)


@pytest.mark.parametrize(
    ("tenant_id", "object_id"),
    [("not-a-guid", ALICE), (TENANT, "alice@example.test"), (TENANT, ALICE.upper())],
    ids=["tenant", "object", "upper-case"],
)
def test_only_microsofts_ids_make_a_link(db, reviewer, tenant_id, object_id):
    """Covers: M13-REQ-04a"""
    with pytest.raises(IdentityRefused):
        link_identity(
            db, reviewer.id, tenant_id=tenant_id, object_id=object_id, username="a", actor="x"
        )


def test_unlinking_frees_both_sides_and_is_audited(db, reviewer, auditor):
    """Covers: M13-REQ-05d, M13-REQ-05e"""
    linked = _link(db, reviewer)
    ended = unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    assert ended.unlinked_by == "admin-1"
    assert find_link(db, TENANT, ALICE) is None
    assert link_of(db, reviewer.id) is None
    assert _link(db, auditor).principal_id == auditor.id
    actions = [(e.action, e.actor) for e in _audit(db, "identity")]
    assert ("identity.linked", "admin-1") in actions
    assert ("identity.unlinked", "admin-1") in actions


def test_unlinking_twice_is_a_conflict(db, reviewer):
    """Covers: M13-REQ-05d, ADR-0003"""
    linked = _link(db, reviewer)
    unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    with pytest.raises(ConflictError):
        unlink_identity(db, linked.id, expected_version=linked.version + 1, actor="admin-1")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE principal_identities SET object_id = '" + BOB + "'",
        "UPDATE principal_identities SET principal_id = principal_id + 1",
        "UPDATE principal_identities SET username = 'mallory'",
        "DELETE FROM principal_identities",
    ],
    ids=["account", "principal", "username", "delete"],
)
def test_the_database_lets_a_link_only_end(db, reviewer, sql):
    """Covers: M13-REQ-04d, ADR-0004"""
    _link(db, reviewer)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)


# Enrolment codes ----------------------------------------------------------------


def test_a_code_is_shown_once_and_stored_only_as_a_hash(db, reviewer):
    """Covers: M13-REQ-05a"""
    issued = issue_enrolment_code(db, reviewer.id, actor="admin-1")
    assert issued.code not in repr(issued)
    dump = "\n".join(db.iterdump())
    assert issued.code not in dump
    assert issued.code.replace("-", "") not in dump


def test_a_code_reads_aloud_without_ambiguity(db, reviewer):
    """Covers: M13-REQ-05a"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    groups = code.split("-")
    assert [len(g) for g in groups] == [5, 5, 5, 5]
    assert not set(code) & set("ILOU")


def test_a_code_is_read_however_it_is_typed(db, reviewer):
    """Covers: M13-REQ-05b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    assert normalise_code(f"  {code.lower().replace('-', ' ')} ") == code.replace("-", "")
    assert normalise_code("0" * 20) == normalise_code("O" * 20)
    assert normalise_code("1" * 20) == normalise_code("l" * 20) == normalise_code("I" * 20)
    for bad in (None, 7, "", "short", "U" * 20, "0" * 21):
        assert normalise_code(bad) is None


def test_the_right_code_links_the_account_once(db, reviewer):
    """Covers: M13-REQ-05b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    linked = redeem_enrolment_code(db, code, **_account())
    assert linked.principal_id == reviewer.id
    assert linked.linked_by == reviewer.name
    unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, code, **_account())


def test_a_code_expires(db, reviewer):
    """Covers: M13-REQ-05a"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1", now=NOW).code
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, code, **_account(), now=NOW + ENROLMENT_TTL)
    assert redeem_enrolment_code(
        db, code, **_account(), now=NOW + ENROLMENT_TTL - timedelta(seconds=1)
    )


def test_a_new_code_cancels_the_last(db, reviewer):
    """Covers: M13-REQ-05a"""
    first = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    second = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, first, **_account())
    assert redeem_enrolment_code(db, second, **_account()).principal_id == reviewer.id


def test_every_refusal_says_the_same_thing(db, reviewer, auditor):
    """Covers: M13-REQ-05c, ADR-0010"""
    cancelled = issue_enrolment_code(db, auditor.id, actor="admin-1").code
    issue_enrolment_code(db, auditor.id, actor="admin-1")
    messages = set()
    for typed in ("nonsense", "0" * 20, cancelled):
        with pytest.raises(EnrolmentRefused) as refused:
            redeem_enrolment_code(db, typed, **_account())
        messages.add(str(refused.value))
    assert len(messages) == 1


def test_a_code_does_not_link_an_account_already_linked(db, reviewer, auditor):
    """Covers: M13-REQ-04d"""
    _link(db, reviewer)
    code = issue_enrolment_code(db, auditor.id, actor="admin-1").code
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, code, **_account())
    # The refusal left the code unused.
    assert redeem_enrolment_code(db, code, **_account(BOB)).principal_id == auditor.id


def test_a_code_stops_working_when_its_principal_is_deactivated(db, reviewer):
    """Covers: M13-REQ-05b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    deactivate_principal(db, reviewer.id, expected_version=reviewer.version, actor="admin-1")
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, code, **_account())


def test_no_code_for_an_agent_or_a_linked_principal(db, principals, reviewer):
    """Covers: M13-REQ-04e, M13-REQ-05a"""
    with pytest.raises(IdentityRefused, match="agent"):
        issue_enrolment_code(db, principals["agent"].principal.id, actor="admin-1")
    _link(db, reviewer)
    with pytest.raises(IdentityRefused, match="unlink it first"):
        issue_enrolment_code(db, reviewer.id, actor="admin-1")


def test_issuing_and_using_a_code_are_audited(db, reviewer):
    """Covers: M13-REQ-05e"""
    first = issue_enrolment_code(db, reviewer.id, actor="admin-1")
    second = issue_enrolment_code(db, reviewer.id, actor="admin-1")
    redeem_enrolment_code(db, second.code, **_account())
    entries = _audit(db, "enrolment_code")
    assert [(e.action, e.actor, e.entity_id) for e in entries] == [
        ("enrolment_code.issued", "admin-1", first.id),
        ("enrolment_code.issued", "admin-1", second.id),
    ]
    assert entries[1].detail["cancelled"] == [first.id]
    linked = _audit(db, "identity")[0]
    assert (linked.action, linked.actor) == ("identity.linked", reviewer.name)
    assert first.code not in str([e.detail for e in entries])


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE enrolment_codes SET expires_at = '9999'",
        "UPDATE enrolment_codes SET principal_id = principal_id + 1",
        "UPDATE enrolment_codes SET used_at = 'u', cancelled_at = 'c'",
    ],
    ids=["expiry", "principal", "both"],
)
def test_the_database_lets_a_code_only_close(db, reviewer, sql):
    """Covers: M13-REQ-05a"""
    issue_enrolment_code(db, reviewer.id, actor="admin-1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)


def test_the_database_keeps_one_open_code_per_principal(db, reviewer):
    """Covers: M13-REQ-05a"""
    issue_enrolment_code(db, reviewer.id, actor="admin-1")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO enrolment_codes"
            " (principal_id, code_hash, created_at, created_by, expires_at)"
            " VALUES (?, ?, 'a', 'admin-1', 'b')",
            (reviewer.id, "0" * 64),
        )


# Sign-in attempts ---------------------------------------------------------------


def test_an_attempts_secrets_stay_on_the_server(db):
    """Covers: M13-REQ-02b"""
    token, attempt = start_attempt(db)
    assert current_attempt(db, token) == attempt
    assert token not in "\n".join(db.iterdump())
    assert attempt.nonce not in repr(attempt)
    assert attempt.code_verifier not in repr(attempt)
    assert 43 <= len(attempt.code_verifier) <= 128


def test_each_attempt_is_new(db):
    """Covers: M13-REQ-02a"""
    (one, a), (two, b) = start_attempt(db), start_attempt(db)
    assert one != two
    assert len({a.state, b.state, a.nonce, b.nonce}) == 4


def test_an_attempt_expires(db):
    """Covers: M13-REQ-02b"""
    token, _ = start_attempt(db, now=NOW)
    assert current_attempt(db, token, now=NOW + ATTEMPT_TTL - timedelta(seconds=1))
    assert current_attempt(db, token, now=NOW + ATTEMPT_TTL) is None


@pytest.mark.parametrize("token", [None, "", "not-a-token"])
def test_no_token_or_an_unknown_one_finds_no_attempt(db, token):
    """Covers: M13-REQ-02c"""
    assert current_attempt(db, token) is None


def test_an_attempt_comes_back_once(db):
    """Covers: M13-REQ-02b, M13-REQ-02c"""
    _, attempt = start_attempt(db)
    returned = mark_returned(db, attempt, attempt.state)
    assert returned is not None and returned.returned_at is not None
    assert mark_returned(db, returned, attempt.state) is None
    # A stale copy read before the return loses the race, too.
    with pytest.raises(ConflictError):
        mark_returned(db, attempt, attempt.state)


@pytest.mark.parametrize("state", [None, "", "x" * 43, 12])
def test_a_wrong_state_spends_the_attempt(db, state):
    """Covers: M13-REQ-02c"""
    token, attempt = start_attempt(db)
    assert mark_returned(db, attempt, state) is None
    assert current_attempt(db, token) is None


def test_an_account_is_held_only_after_microsoft_sent_it_back(db):
    """Covers: M13-REQ-04b"""
    token, attempt = start_attempt(db)
    with pytest.raises(Exception, match="only after"):
        hold_account(db, attempt, **_account())
    returned = mark_returned(db, attempt, attempt.state)
    held = hold_account(db, returned, **_account())
    assert held.holds_account and held.object_id == ALICE
    assert current_attempt(db, token) == held


def test_the_fifth_wrong_code_ends_the_attempt(db):
    """Covers: M13-REQ-05c"""
    token, attempt = start_attempt(db)
    attempt = hold_account(db, mark_returned(db, attempt, attempt.state), **_account())
    for n in range(1, CODE_TRIES):
        attempt = count_code_try(db, attempt)
        assert attempt.code_tries == n and attempt.ended_at is None
    count_code_try(db, attempt)
    assert current_attempt(db, token) is None


def test_an_ended_attempt_is_gone(db):
    """Covers: M13-REQ-02b"""
    token, attempt = start_attempt(db)
    end_attempt(db, attempt)
    assert current_attempt(db, token) is None


# Sessions -----------------------------------------------------------------------


def test_a_link_starts_a_session_for_its_principal(db, reviewer):
    """Covers: M13-REQ-06a, M13-REQ-06c"""
    linked = _link(db, reviewer)
    token, session = sign_in_with_identity(db, linked)
    found = current_session(db, token)
    assert found == session
    assert found.principal.id == reviewer.id
    assert (found.identity_id, found.api_key_id) == (linked.id, None)
    start = _audit(db, "web_session")[-1]
    assert start.detail == {"method": "microsoft", "identity_id": linked.id}


def test_a_key_session_says_so_in_the_audit_log(db, principals):
    """Covers: M13-REQ-06c"""
    from countersign.auth.sessions import sign_in

    sign_in(db, principals["reviewer"].raw_key)
    start = _audit(db, "web_session")[-1]
    assert start.detail == {"method": "key", "api_key_id": principals["reviewer"].key.id}


def test_unlinking_ends_the_session_at_once(db, reviewer):
    """Covers: M13-REQ-05d, M13-REQ-06a"""
    linked = _link(db, reviewer)
    token, _ = sign_in_with_identity(db, linked)
    unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    assert current_session(db, token) is None


def test_deactivating_ends_a_linked_session_at_once(db, reviewer):
    """Covers: M13-REQ-06a"""
    token, _ = sign_in_with_identity(db, _link(db, reviewer))
    deactivate_principal(db, reviewer.id, expected_version=reviewer.version, actor="admin-1")
    assert current_session(db, token) is None


def test_an_ended_link_or_deactivated_principal_starts_no_session(db, reviewer):
    """Covers: M13-REQ-04b, M13-REQ-06a"""
    from countersign.auth.principals import AuthenticationError

    linked = _link(db, reviewer)
    unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    with pytest.raises(AuthenticationError):
        sign_in_with_identity(db, linked)
    relinked = _link(db, reviewer, BOB)
    deactivate_principal(db, reviewer.id, expected_version=reviewer.version, actor="admin-1")
    with pytest.raises(AuthenticationError):
        sign_in_with_identity(db, relinked)


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("api_key_id, identity_id", "NULL, NULL"),
        ("api_key_id, identity_id", "1, 1"),
    ],
    ids=["neither", "both"],
)
def test_a_session_is_started_with_a_key_or_a_link(db, reviewer, columns, values):
    """Covers: M13-REQ-06a"""
    _link(db, reviewer)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            f"INSERT INTO web_sessions (token_hash, {columns}, principal_id, csrf_token,"
            f" created_at, expires_at) VALUES (?, {values}, ?, ?, 'a', 'b')",
            ("0" * 64, reviewer.id, "c" * 32),
        )


def test_a_link_session_belongs_to_the_links_principal(db, reviewer, auditor):
    """Covers: M13-REQ-06a"""
    linked = _link(db, reviewer)
    with pytest.raises(sqlite3.IntegrityError, match="link's principal"):
        db.execute(
            "INSERT INTO web_sessions (token_hash, identity_id, principal_id, csrf_token,"
            " created_at, expires_at) VALUES (?, ?, ?, ?, 'a', 'b')",
            ("0" * 64, linked.id, auditor.id, "c" * 32),
        )


# The upgrade --------------------------------------------------------------------


def test_the_upgrade_keeps_every_key_session_and_its_id(tmp_path):
    """Audit entries cite sessions by id, so the rebuilt table keeps each
    row's id and never hands out an old one again, even one whose row is
    gone.

    Covers: M13-REQ-06a, ADR-0015
    """
    from countersign.auth.keys import generate_key, hash_key
    from countersign.auth.sessions import sign_in
    from countersign.db import connect
    from countersign.db.connection import _migrations

    raw_key, prefix = generate_key()
    # A database at version 7 with sessions in it, then the upgrade.
    raw = sqlite3.connect(tmp_path / "v7.db", isolation_level=None)
    for number, sql in _migrations()[:7]:
        raw.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO principals (id, name, role, created_at, updated_at)"
        " VALUES (1, 'admin-1', 'admin', 't', 't')"
    )
    raw.execute(
        "INSERT INTO api_keys (id, principal_id, prefix, key_hash, created_at, updated_at)"
        " VALUES (1, 1, ?, ?, 't', 't')",
        (prefix, hash_key(raw_key)),
    )
    for session_id in (1, 2, 3):
        raw.execute(
            "INSERT INTO web_sessions (id, token_hash, api_key_id, principal_id, csrf_token,"
            " created_at, expires_at) VALUES (?, ?, 1, 1, ?, 'a', 'b')",
            (session_id, f"{session_id}" * 64, "c" * 32),
        )
    raw.execute("DELETE FROM web_sessions WHERE id = 3")
    raw.close()

    conn = connect(tmp_path / "v7.db")
    try:
        rows = conn.execute("SELECT id, api_key_id, identity_id FROM web_sessions").fetchall()
        assert [tuple(r) for r in rows] == [(1, 1, None), (2, 1, None)]
        _, session = sign_in(conn, raw_key)
        assert session.id == 4
        triggers = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        }
        assert {"web_sessions_only_end", "web_sessions_identity_matches"} <= triggers
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE web_sessions SET csrf_token = ? WHERE id = 1", ("d" * 32,))
    finally:
        conn.close()
