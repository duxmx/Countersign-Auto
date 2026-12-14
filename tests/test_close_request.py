"""Closing a request by hand (M11, ADR-0018)."""

from __future__ import annotations

import pytest

from countersign import operations as ops
from countersign.db import (
    ActionStatus,
    ConflictError,
    Outcome,
    RequestStatus,
    claim_action,
    decide_action,
    finish_action,
    get_request,
    ingest_request,
    list_audit,
    propose_action,
    set_request_status,
)
from countersign.db.errors import CloseRefused


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


def in_review(db, *statuses: str) -> int:
    """A request in review with one proposal in each of ``statuses``."""
    request = ingest_request(
        db,
        source_message_id="<close@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request
    for status in statuses:
        action = propose_action(
            db, request_id=request.id, kind="create_ticket", payload={}, proposed_by="agent-1"
        )
        if status == "pending":
            continue
        decision = ActionStatus.REJECTED if status == "rejected" else ActionStatus.APPROVED
        action = decide_action(
            db, action.id, expected_version=1, decision=decision, decided_by="reviewer-1"
        )
        if status in ("rejected", "approved"):
            continue
        action = claim_action(db, action.id, expected_version=action.version, actor="agent-1")
        if status == "executing":
            continue
        outcome = {"executed": Outcome.EXECUTED, "failed": Outcome.FAILED}.get(
            status, Outcome.UNKNOWN
        )
        finish_action(db, action.id, expected_version=action.version, outcome=outcome, actor="a")
    set_request_status(
        db, request.id, expected_version=1, status=RequestStatus.IN_REVIEW, actor="agent-1"
    )
    return request.id


def close(db, reviewer, request_id, reason="Ticket rejected; requester withdrew the request."):
    version = get_request(db, request_id).version
    return ops.close_request(db, reviewer, request_id, expected_version=version, reason=reason)


@pytest.mark.parametrize(
    "statuses", [(), ("rejected",), ("executed", "rejected"), ("failed",), ("executed",)]
)
def test_a_request_with_only_finished_proposals_can_be_closed(db, reviewer, statuses):
    """Covers: M11-REQ-02a, M11-REQ-02b"""
    request_id = in_review(db, *statuses)
    assert close(db, reviewer, request_id).status == RequestStatus.CLOSED


@pytest.mark.parametrize("open_status", ["pending", "approved", "executing", "unknown"])
def test_an_open_proposal_blocks_closing_and_is_named(db, reviewer, open_status):
    """An approved action would still be sent, and a pending one could
    still be approved, about a case the record calls closed.

    Covers: M11-REQ-02b"""
    request_id = in_review(db, "rejected", open_status)
    before = len(list_audit(db))
    with pytest.raises(CloseRefused, match=rf"A-0002 \({open_status}\)"):
        close(db, reviewer, request_id)
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW
    assert len(list_audit(db)) == before


def test_only_a_request_in_review_can_be_closed(db, reviewer):
    """Covers: M11-REQ-02a"""
    request_id = in_review(db)
    close(db, reviewer, request_id)
    with pytest.raises(CloseRefused, match="is closed"):
        close(db, reviewer, request_id)
    received = ingest_request(
        db,
        source_message_id="<received@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request
    with pytest.raises(CloseRefused, match="is received"):
        close(db, reviewer, received.id)


@pytest.mark.parametrize("reason", ["", "   ", "x" * 2001, None])
def test_a_reason_is_required(db, reviewer, reason):
    """Covers: M11-REQ-03a"""
    request_id = in_review(db, "rejected")
    with pytest.raises(CloseRefused, match="reason"):
        close(db, reviewer, request_id, reason=reason)
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


def test_the_close_is_version_checked(db, reviewer):
    """Covers: M11-REQ-02d"""
    request_id = in_review(db, "rejected")
    stale = get_request(db, request_id).version - 1
    with pytest.raises(ConflictError):
        ops.close_request(db, reviewer, request_id, expected_version=stale, reason="Duplicate.")
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


def test_the_audit_entry_says_who_closed_it_by_hand_and_why(db, reviewer):
    """Covers: M11-REQ-03b"""
    request_id = in_review(db, "rejected")
    close(db, reviewer, request_id, reason="  Duplicate of VR-0003.  ")
    entry = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert entry.actor == "reviewer-1"
    assert entry.action == "request.status_changed"
    assert entry.detail["status"] == "closed"
    assert entry.detail["closed_by_hand"] is True
    assert entry.detail["reason"] == "Duplicate of VR-0003."


def test_only_the_reviewer_role_may_close(principals):
    """Covers: M11-REQ-01a"""
    from countersign.auth import ROLE_PERMISSIONS, Permission, Role

    holders = {role for role in Role if Permission.REQUEST_CLOSE in ROLE_PERMISSIONS[role]}
    assert holders == {Role.REVIEWER}
