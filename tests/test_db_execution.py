"""The action lifecycle (ADR-0012): the claim, the outcomes, a person settling
an unknown, and the database rules underneath, tested with raw SQL."""

from __future__ import annotations

import sqlite3

import pytest

from countersign.db import (
    ActionStatus,
    ConflictError,
    Outcome,
    claim_action,
    connect,
    decide_action,
    expire_claims,
    finish_action,
    get_action,
    ingest_request,
    list_actions,
    list_audit,
    list_requests,
    propose_action,
    resolve_action,
)
from countersign.db import actions as actions_module
from countersign.db.connection import _migrations
from countersign.db.models import RequestStatus


@pytest.fixture
def request_id(db):
    return ingest_request(
        db,
        source_message_id="<exec@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent",
    ).request.id


def propose(db, request_id):
    return propose_action(
        db,
        request_id=request_id,
        kind="create_ticket",
        payload={"summary": "Assess Acme"},
        proposed_by="agent",
    )


def approved(db, request_id):
    action = propose(db, request_id)
    return decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="reviewer"
    )


def executing(db, request_id):
    action = approved(db, request_id)
    return claim_action(db, action.id, expected_version=action.version, actor="executor")


def finished(db, request_id, outcome):
    action = executing(db, request_id)
    return finish_action(
        db, action.id, expected_version=action.version, outcome=outcome, actor="executor"
    )


def in_status(db, request_id, status: ActionStatus):
    """An action brought to ``status`` through the data layer."""
    if status is ActionStatus.PENDING:
        return propose(db, request_id)
    if status is ActionStatus.APPROVED:
        return approved(db, request_id)
    if status is ActionStatus.REJECTED:
        action = propose(db, request_id)
        return decide_action(
            db, action.id, expected_version=1, decision=ActionStatus.REJECTED, decided_by="r"
        )
    if status is ActionStatus.EXECUTING:
        return executing(db, request_id)
    return finished(db, request_id, Outcome(status.value))


def audited(db, action_id):
    return [e.action for e in list_audit(db, entity_type="action", entity_id=action_id)]


# Outcomes ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "status", "audit"),
    [
        (Outcome.EXECUTED, ActionStatus.EXECUTED, "action.executed"),
        (Outcome.FAILED, ActionStatus.FAILED, "action.failed"),
        (Outcome.UNKNOWN, ActionStatus.UNKNOWN, "action.unknown"),
        (Outcome.RELEASED, ActionStatus.APPROVED, "action.released"),
    ],
)
def test_each_outcome_leads_to_its_status(db, request_id, outcome, status, audit):
    """Covers: M6-REQ-04b, M6-REQ-05b"""
    action = executing(db, request_id)
    done = finish_action(
        db,
        action.id,
        expected_version=action.version,
        outcome=outcome,
        actor="executor",
        detail="why",
    )
    assert done.status is status
    assert done.outcome_detail == "why"
    assert audited(db, action.id)[-1] == audit
    assert (done.executed_at is not None) is (outcome is Outcome.EXECUTED)


def test_a_release_clears_the_claim_so_the_action_can_run_again(db, request_id):
    """Covers: M6-REQ-04b"""
    released = finished(db, request_id, Outcome.RELEASED)
    assert released.claimed_by is None and released.claimed_at is None
    again = claim_action(db, released.id, expected_version=released.version, actor="executor-2")
    assert again.claimed_by == "executor-2"


def test_a_failure_keeps_the_record_of_who_acted(db, request_id):
    """Covers: M6-REQ-05b"""
    assert finished(db, request_id, Outcome.FAILED).claimed_by == "executor"


def test_only_an_executing_action_can_finish(db, request_id):
    """Covers: M6-REQ-03a, ADR-0012"""
    action = approved(db, request_id)
    with pytest.raises(ConflictError, match="approved"):
        finish_action(
            db, action.id, expected_version=action.version, outcome=Outcome.EXECUTED, actor="x"
        )


# Settling an unknown ----------------------------------------------------------


@pytest.mark.parametrize(
    ("happened", "status"), [(True, ActionStatus.EXECUTED), (False, ActionStatus.APPROVED)]
)
def test_a_person_settles_an_unknown_outcome(db, request_id, happened, status):
    """Covers: M6-REQ-05a, M6-REQ-05b"""
    unknown = finished(db, request_id, Outcome.UNKNOWN)
    settled = resolve_action(
        db,
        unknown.id,
        expected_version=unknown.version,
        happened=happened,
        actor="reviewer",
        note="checked the sent folder",
    )
    assert settled.status is status
    entry = list_audit(db, entity_type="action", entity_id=unknown.id)[-1]
    assert (entry.action, entry.actor) == ("action.resolved", "reviewer")
    assert entry.detail["happened"] is happened
    assert entry.detail["note"] == "checked the sent folder"


def test_only_an_unknown_outcome_can_be_settled(db, request_id):
    """Covers: M6-REQ-05a"""
    action = approved(db, request_id)
    with pytest.raises(ConflictError):
        resolve_action(db, action.id, expected_version=action.version, happened=True, actor="r")


# Stale claims -----------------------------------------------------------------


def test_a_stale_claim_becomes_unknown(db, request_id):
    """The executor died mid-call: the call may have happened, so the action
    waits for a person rather than running again.

    Covers: M6-REQ-04c, ADR-0012
    """
    stale = executing(db, request_id)
    fresh = executing(db, request_id)
    db.execute(
        "UPDATE proposed_actions SET claimed_at = '2026-01-01T00:00:00+00:00'"
        " WHERE id = ? AND version = ?",
        (stale.id, stale.version),
    )
    expired = expire_claims(db, claimed_before="2026-06-01T00:00:00+00:00", actor="agent")
    assert [a.id for a in expired] == [stale.id]
    assert get_action(db, stale.id).status is ActionStatus.UNKNOWN
    assert "claim expired" in get_action(db, stale.id).outcome_detail
    assert get_action(db, fresh.id).status is ActionStatus.EXECUTING


def test_a_claim_finished_meanwhile_is_not_overwritten(db, request_id, monkeypatch):
    """Covers: M6-REQ-04c, ADR-0003"""
    action = executing(db, request_id)
    real_finish = actions_module.finish_action

    def executor_finishes_first(conn, action_id, **kwargs):
        current = get_action(conn, action_id)
        real_finish(
            conn,
            action_id,
            expected_version=current.version,
            outcome=Outcome.EXECUTED,
            actor="executor",
        )
        return real_finish(conn, action_id, **kwargs)

    monkeypatch.setattr(actions_module, "finish_action", executor_finishes_first)
    expired = expire_claims(db, claimed_before="9999-01-01T00:00:00+00:00", actor="agent")
    assert expired == []
    assert get_action(db, action.id).status is ActionStatus.EXECUTED


# The database floor -----------------------------------------------------------

FORBIDDEN = [
    (ActionStatus.PENDING, "executing"),
    (ActionStatus.PENDING, "executed"),
    (ActionStatus.APPROVED, "executed"),
    (ActionStatus.REJECTED, "approved"),
    (ActionStatus.REJECTED, "executing"),
    (ActionStatus.EXECUTED, "approved"),
    (ActionStatus.EXECUTED, "executing"),
    (ActionStatus.FAILED, "approved"),
    (ActionStatus.UNKNOWN, "executing"),
    (ActionStatus.UNKNOWN, "failed"),
]


@pytest.mark.parametrize(("start", "target"), FORBIDDEN, ids=lambda v: str(v))
def test_the_database_refuses_transitions_outside_the_lifecycle(db, request_id, start, target):
    """Even raw SQL cannot execute an unapproved action or reopen a closed one.

    Covers: M6-REQ-03b, ADR-0012, ADR-0001
    """
    action = in_status(db, request_id, start)
    with pytest.raises(sqlite3.IntegrityError, match="status change not allowed"):
        db.execute(
            "UPDATE proposed_actions SET status = ?, version = version + 1"
            " WHERE id = ? AND version = ?",
            (target, action.id, action.version),
        )


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("payload", '{"summary": "something else"}'),
        ("kind", "send_email"),
        ("proposed_by", "someone-else"),
        ("request_id", 1),
    ],
)
@pytest.mark.parametrize("start", [ActionStatus.PENDING, ActionStatus.APPROVED])
def test_what_was_proposed_cannot_change(db, request_id, column, value, start):
    """Covers: M6-REQ-02b, ADR-0012"""
    action = in_status(db, request_id, start)
    if column == "request_id":
        value = ingest_request(
            db,
            source_message_id="<other@example.com>",
            sender="s@example.com",
            subject="s",
            body="b",
            received_at="2026-12-11T09:00:00+00:00",
            actor="agent",
        ).request.id
    with pytest.raises(sqlite3.IntegrityError, match="content is fixed"):
        db.execute(
            f"UPDATE proposed_actions SET {column} = ?, version = version + 1"
            " WHERE id = ? AND version = ?",
            (value, action.id, action.version),
        )


def test_who_decided_cannot_change(db, request_id):
    """Covers: M6-REQ-02b, ADR-0012"""
    action = approved(db, request_id)
    with pytest.raises(sqlite3.IntegrityError, match="content is fixed"):
        db.execute(
            "UPDATE proposed_actions SET decided_by = 'other', version = version + 1"
            " WHERE id = ? AND version = ?",
            (action.id, action.version),
        )


@pytest.mark.parametrize("start", [ActionStatus.PENDING, ActionStatus.REJECTED])
def test_an_action_is_never_deleted(db, request_id, start):
    """Covers: ADR-0012"""
    action = in_status(db, request_id, start)
    with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
        db.execute("DELETE FROM proposed_actions WHERE id = ?", (action.id,))


def test_an_executing_action_names_its_claimant(db, request_id):
    """Covers: M6-REQ-04a"""
    action = executing(db, request_id)
    with pytest.raises(sqlite3.IntegrityError, match="claim_matches_status"):
        db.execute(
            "UPDATE proposed_actions SET claimed_by = NULL, version = version + 1"
            " WHERE id = ? AND version = ?",
            (action.id, action.version),
        )


# Reads and the migration ------------------------------------------------------


def test_actions_and_requests_are_listed_by_status_oldest_first(db, request_id):
    """Covers: M6-REQ-07a"""
    first, second = approved(db, request_id), approved(db, request_id)
    propose(db, request_id)
    assert [a.id for a in list_actions(db, ActionStatus.APPROVED)] == [first.id, second.id]
    assert [r.id for r in list_requests(db, RequestStatus.RECEIVED)] == [request_id]
    assert list_requests(db, RequestStatus.CLOSED) == []


def plan(db, sql, params):
    return " | ".join(r["detail"] for r in db.execute(f"EXPLAIN QUERY PLAN {sql}", params))


def test_the_status_scans_use_their_indexes(db):
    """Covers: M6-REQ-07a, JD-R4"""
    action_plan = plan(db, actions_module.STATUS_SQL, ("approved", 10))
    assert "ix_actions_queue" in action_plan
    assert "TEMP B-TREE" not in action_plan
    request_plan = plan(
        db,
        "SELECT * FROM vendor_requests WHERE status = ? ORDER BY id LIMIT ?",
        ("received", 10),
    )
    assert "ix_requests_status" in request_plan


def test_migration_keeps_every_existing_action(tmp_path):
    """A database at version 4, holding actions in every old status, comes
    through the table rebuild intact.

    Covers: M6-REQ-03b
    """
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, sql in _migrations()[:4]:
        raw.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO vendor_requests (id, source_message_id, sender, subject, body,"
        " received_at, created_at, updated_at) VALUES (1, '<m>', 's', 's', 'b', 't', 't', 't')"
    )
    rows = [
        (1, "pending", None, None, 1),
        (2, "approved", "rev", "2026-12-01", 2),
        (3, "rejected", "rev", "2026-12-02", 2),
        (4, "executed", "rev", "2026-12-03", 3),
    ]
    for action_id, status, decided_by, decided_at, version in rows:
        raw.execute(
            "INSERT INTO proposed_actions (id, request_id, kind, payload, status, proposed_by,"
            " decided_by, decided_at, version, created_at, updated_at)"
            " VALUES (?, 1, 'k', '{}', ?, 'agent', ?, ?, ?, 'c', 'u')",
            (action_id, status, decided_by, decided_at, version),
        )
    raw.close()

    conn = connect(path)
    try:
        after = {a: get_action(conn, a) for a in range(1, 5)}
        assert [after[a].status.value for a in range(1, 5)] == [r[1] for r in rows]
        assert [after[a].version for a in range(1, 5)] == [r[4] for r in rows]
        assert after[4].executed_at == "u"
        assert after[2].result == {}
        # The rebuilt table still enforces the old floor.
        with pytest.raises(sqlite3.IntegrityError, match="no_self_approval"):
            conn.execute(
                "UPDATE proposed_actions SET status = 'approved', decided_by = 'agent',"
                " decided_at = 'now', version = version + 1 WHERE id = 1 AND version = 1"
            )
    finally:
        conn.close()
