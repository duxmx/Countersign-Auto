import sqlite3

import pytest

from countersign.db import (
    ActionStatus,
    ConflictError,
    NotFoundError,
    Outcome,
    RequestClosedError,
    RequestStatus,
    SelfApprovalError,
    claim_action,
    decide_action,
    finish_action,
    get_action,
    ingest_request,
    list_audit,
    propose_action,
    set_request_status,
)
from countersign.db import actions as actions_module


@pytest.fixture
def request_id(db):
    return ingest_request(
        db,
        source_message_id="<msg-1@example.com>",
        sender="scientist@example.com",
        subject="New CRO",
        body="Please onboard Acme Labs.",
        received_at="2026-12-11T09:00:00+00:00",
        actor="ingestion",
    ).request.id


@pytest.fixture
def action(db, request_id):
    return propose_action(
        db,
        request_id=request_id,
        kind="create_ticket",
        payload={"summary": "Assess Acme Labs"},
        proposed_by="agent",
    )


def _actions_audited(db, action_id):
    return [e.action for e in list_audit(db, entity_type="action", entity_id=action_id)]


def test_proposal_is_pending_and_audited(db, action):
    """Covers: M1-REQ-04c"""
    assert action.status is ActionStatus.PENDING
    assert action.version == 1
    assert action.payload == {"summary": "Assess Acme Labs"}
    assert action.decided_by is None
    assert _actions_audited(db, action.id) == ["action.proposed"]


def test_proposal_for_missing_request_is_not_found(db):
    """Covers: M1-REQ-03e"""
    with pytest.raises(NotFoundError):
        propose_action(db, request_id=999, kind="k", payload={}, proposed_by="agent")


def test_approval_records_the_decision(db, action):
    """Covers: M1-REQ-03c, M1-REQ-04c"""
    decided = decide_action(
        db,
        action.id,
        expected_version=1,
        decision=ActionStatus.APPROVED,
        decided_by="reviewer",
        note="looks right",
    )
    assert decided.status is ActionStatus.APPROVED
    assert decided.decided_by == "reviewer"
    assert decided.decided_at is not None
    assert decided.version == 2
    assert get_action(db, action.id) == decided
    assert _actions_audited(db, action.id) == ["action.proposed", "action.approved"]


def test_stale_decision_is_a_conflict(db, action):
    """A second reviewer acting on the same read cannot overwrite the first.

    Covers: M1-REQ-03a, ADR-0003
    """
    decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.REJECTED, decided_by="r1"
    )
    with pytest.raises(ConflictError) as caught:
        decide_action(
            db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="r2"
        )
    assert caught.value.current_version == 2
    assert get_action(db, action.id).status is ActionStatus.REJECTED
    assert _actions_audited(db, action.id) == ["action.proposed", "action.rejected"]


def test_decided_action_cannot_be_decided_again(db, action):
    """Even with the current version, only a pending action takes a decision.

    Covers: M1-REQ-03a
    """
    decided = decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.REJECTED, decided_by="r1"
    )
    with pytest.raises(ConflictError, match="rejected"):
        decide_action(
            db,
            action.id,
            expected_version=decided.version,
            decision=ActionStatus.APPROVED,
            decided_by="r2",
        )


def test_decision_must_be_approve_or_reject(db, action):
    """Covers: M1-REQ-03a"""
    with pytest.raises(ValueError):
        decide_action(
            db, action.id, expected_version=1, decision=ActionStatus.EXECUTED, decided_by="r"
        )


def test_decision_on_missing_action_is_not_found(db):
    """Covers: M1-REQ-03e"""
    with pytest.raises(NotFoundError):
        decide_action(db, 999, expected_version=1, decision=ActionStatus.APPROVED, decided_by="r")


def test_proposer_cannot_decide_its_own_action(db, action):
    """Covers: M1-REQ-06a, ADR-0001"""
    with pytest.raises(SelfApprovalError):
        decide_action(
            db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="agent"
        )
    assert get_action(db, action.id).status is ActionStatus.PENDING
    assert _actions_audited(db, action.id) == ["action.proposed"]


def test_database_rejects_self_approval(db, action):
    """The constraint holds even for SQL that bypasses decide_action.

    Covers: M1-REQ-06a, ADR-0001
    """
    with pytest.raises(sqlite3.IntegrityError, match="no_self_approval"):
        db.execute(
            "UPDATE proposed_actions SET status = 'approved', decided_by = proposed_by,"
            " decided_at = 't', version = version + 1 WHERE id = ? AND version = 1",
            (action.id,),
        )


def test_pending_action_cannot_carry_a_decision(db, action):
    """Covers: M1-REQ-06b"""
    with pytest.raises(sqlite3.IntegrityError, match="decision_matches_status"):
        db.execute(
            "UPDATE proposed_actions SET decided_by = 'reviewer', version = version + 1"
            " WHERE id = ? AND version = 1",
            (action.id,),
        )


def test_decided_action_must_name_its_decider(db, action):
    """Covers: M1-REQ-06b"""
    with pytest.raises(sqlite3.IntegrityError, match="decision_matches_status"):
        db.execute(
            "UPDATE proposed_actions SET status = 'approved', version = version + 1"
            " WHERE id = ? AND version = 1",
            (action.id,),
        )


def _approve(db, action):
    return decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="reviewer"
    )


def test_approved_action_can_be_claimed_and_executed(db, action):
    """M6 put a claim between approval and execution (ADR-0012); the M1
    behaviour, an approved action recorded as executed, still holds.

    Covers: M1-REQ-03c, M1-REQ-04c, M6-REQ-04a
    """
    approved = _approve(db, action)
    claimed = claim_action(db, action.id, expected_version=approved.version, actor="executor")
    assert claimed.status is ActionStatus.EXECUTING
    assert claimed.claimed_by == "executor"
    executed = finish_action(
        db,
        action.id,
        expected_version=claimed.version,
        outcome=Outcome.EXECUTED,
        actor="executor",
        result={"ticket": "INC0010001"},
    )
    assert executed.status is ActionStatus.EXECUTED
    assert executed.version == 4
    assert executed.decided_by == "reviewer"
    assert executed.executed_at is not None
    assert executed.result == {"ticket": "INC0010001"}
    assert _actions_audited(db, action.id)[-2:] == ["action.claimed", "action.executed"]


def test_unapproved_action_cannot_be_executed(db, action):
    """Nothing reaches another system without an approval.

    Covers: M1-REQ-03a, ADR-0001
    """
    with pytest.raises(ConflictError, match="pending"):
        claim_action(db, action.id, expected_version=1, actor="executor")
    assert get_action(db, action.id).status is ActionStatus.PENDING


def test_stale_execution_is_a_conflict(db, action):
    """Two executors cannot both carry out one approval.

    Covers: M1-REQ-03a, ADR-0003, M6-REQ-04a
    """
    approved = _approve(db, action)
    claim_action(db, action.id, expected_version=approved.version, actor="executor-1")
    with pytest.raises(ConflictError):
        claim_action(db, action.id, expected_version=approved.version, actor="executor-2")
    assert _actions_audited(db, action.id).count("action.claimed") == 1


def test_execution_of_missing_action_is_not_found(db):
    """Covers: M1-REQ-03e"""
    with pytest.raises(NotFoundError):
        claim_action(db, 999, expected_version=1, actor="executor")


def test_failed_audit_write_rolls_back_the_decision(db, action, monkeypatch):
    """Covers: M1-REQ-04d, ADR-0004"""

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("audit write failed")

    monkeypatch.setattr(actions_module, "append_audit", broken)
    with pytest.raises(sqlite3.OperationalError):
        decide_action(
            db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="r"
        )
    assert get_action(db, action.id).status is ActionStatus.PENDING


def test_nothing_can_be_proposed_for_a_closed_request(db, request_id):
    """An approved action runs whatever its request's status, so a proposal
    on a closed request could still be sent about a closed case.

    Covers: M11-REQ-04a"""
    for status, version in ((RequestStatus.IN_REVIEW, 1), (RequestStatus.CLOSED, 2)):
        set_request_status(db, request_id, expected_version=version, status=status, actor="agent")
    with pytest.raises(RequestClosedError):
        propose_action(
            db,
            request_id=request_id,
            kind="create_ticket",
            payload={"summary": "Assess Acme Labs"},
            proposed_by="agent",
        )
    assert db.execute("SELECT count(*) FROM proposed_actions").fetchone()[0] == 0
