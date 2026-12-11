"""ADR-0001 rule 2: no principal approves its own proposal, whatever its role.

These tests break rule 1 on purpose, granting one role both permissions, to
show rule 2 holds on its own. That is the case the previous prototype got
wrong: its admin role held both, and nothing else stopped it.
"""

from types import MappingProxyType

import pytest

from countersign import operations as ops
from countersign.auth import Permission, Role, can, permissions
from countersign.auth.principals import authenticate, issue_key
from countersign.db import ActionStatus, SelfApprovalError, get_action, list_audit


@pytest.fixture
def misconfigured(monkeypatch):
    """A permission table where the agent can both propose and decide."""
    broken = dict(permissions.ROLE_PERMISSIONS)
    broken[Role.AGENT] = broken[Role.AGENT] | {Permission.ACTION_DECIDE}
    monkeypatch.setattr(permissions, "ROLE_PERMISSIONS", MappingProxyType(broken))
    assert can(Role.AGENT, Permission.ACTION_PROPOSE)
    assert can(Role.AGENT, Permission.ACTION_DECIDE)


def _propose_as(db, principal):
    request = ops.ingest(
        db,
        principal,
        source_message_id="<self@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="t",
    ).request
    return ops.propose(
        db,
        principal,
        request_id=request.id,
        kind="create_ticket",
        payload={"summary": "s", "description": "d", "priority": "low"},
    )


def test_proposer_cannot_approve_own_proposal_even_with_both_permissions(
    db, principals, misconfigured
):
    """Covers: M2-REQ-05a, ADR-0001"""
    agent = principals["agent"].principal
    action = _propose_as(db, agent)
    with pytest.raises(SelfApprovalError):
        ops.decide(db, agent, action.id, expected_version=1, decision=ActionStatus.APPROVED)
    assert get_action(db, action.id).status is ActionStatus.PENDING
    decisions = [e for e in list_audit(db) if e.action in {"action.approved", "action.rejected"}]
    assert decisions == []


def test_second_key_does_not_change_identity(db, principals, misconfigured):
    """A principal holding two keys is still one principal.

    Covers: M2-REQ-05b, M2-REQ-01b, ADR-0010
    """
    first = principals["agent"]
    second = issue_key(db, first.principal.id, actor="admin-1")
    action = _propose_as(db, authenticate(db, first.raw_key))
    as_second = authenticate(db, second.raw_key)
    assert as_second == first.principal
    with pytest.raises(SelfApprovalError):
        ops.decide(db, as_second, action.id, expected_version=1, decision=ActionStatus.APPROVED)


def test_a_different_principal_can_still_approve(db, principals, misconfigured):
    """Rule 2 blocks only self-approval, not review in general.

    Covers: M2-REQ-05a
    """
    action = _propose_as(db, principals["agent"].principal)
    decided = ops.decide(
        db,
        principals["reviewer"].principal,
        action.id,
        expected_version=1,
        decision=ActionStatus.APPROVED,
    )
    assert decided.decided_by == "reviewer-1"
