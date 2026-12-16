"""The guarded operations layer: who may do what (M2-REQ-04)."""

import dataclasses
import inspect
from datetime import UTC, datetime

import pytest

from countersign import operations as ops
from countersign.auth import ROLE_PERMISSIONS, PermissionDenied, Role
from countersign.connectors import InboundEmail
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.db import (
    ActionStatus,
    Outcome,
    RequestStatus,
    claim_action,
    decide_action,
    finish_action,
    ingest_request,
    list_audit,
    propose_action,
    set_request_status,
)
from countersign.extraction import VendorFacts
from countersign.extraction.facts import Extraction
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request

TICKET = {"summary": "s", "description": "d", "priority": "low"}

PUBLIC_OPERATIONS = {
    name: fn
    for name, fn in inspect.getmembers(ops, inspect.isfunction)
    if not name.startswith("_") and fn.__module__ == ops.__name__ and name != "requires"
}


def _dump(db):
    tables = [r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}


def _request(db):
    return ingest_request(
        db,
        source_message_id="<ops@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request


def _extracted(db):
    request_id = _request(db).id
    record = Extraction(facts=VendorFacts(vendor_name="Acme"), extractor="heuristic")
    record_extraction(db, request_id, record, actor="agent-1")
    return request_id


def _mailbox_with_one_message():
    return MockMailbox(
        [
            InboundEmail(
                message_id="<polled@example.com>",
                sender="s@example.com",
                subject="s",
                body="b",
                received_at=datetime(2026, 12, 11, 9, tzinfo=UTC),
            )
        ]
    )


def _assessed(db):
    request_id = _extracted(db)
    assess_request(db, request_id, actor="agent-1")
    return request_id


def _pending(db):
    return propose_action(
        db, request_id=_request(db).id, kind="create_ticket", payload={}, proposed_by="agent-1"
    )


def _approved(db):
    action = _pending(db)
    return decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="reviewer-1"
    )


def _unknown(db):
    action = _approved(db)
    claimed = claim_action(db, action.id, expected_version=action.version, actor="agent-1")
    return finish_action(
        db, action.id, expected_version=claimed.version, outcome=Outcome.UNKNOWN, actor="agent-1"
    )


def _closable(db):
    """A request in review whose only proposal was rejected."""
    action = _pending(db)
    decide_action(
        db, action.id, expected_version=1, decision=ActionStatus.REJECTED, decided_by="reviewer-1"
    )
    set_request_status(
        db, action.request_id, expected_version=1, status=RequestStatus.IN_REVIEW, actor="agent-1"
    )
    return action.request_id


def _linked(db, p):
    from countersign.auth.identities import link_identity

    return link_identity(
        db,
        p["auditor"].principal.id,
        tenant_id="11111111-2222-3333-4444-555555555555",
        object_id="aaaaaaaa-0000-0000-0000-000000000001",
        username="auditor@example.test",
        actor="admin-1",
    )


# Per operation: arguments after (conn, principal) that make the call succeed
# when the role is allowed. Built fresh for each test.
SETUPS = {
    "ingest": lambda db, p: (
        (),
        {
            "source_message_id": "<new@example.com>",
            "sender": "s@example.com",
            "subject": "s",
            "body": "b",
            "received_at": "2026-12-11T09:00:00+00:00",
        },
    ),
    "poll_inbox": lambda db, p: ((), {"mailbox": _mailbox_with_one_message()}),
    "propose": lambda db, p: (
        (),
        {"request_id": _request(db).id, "kind": "create_ticket", "payload": TICKET},
    ),
    "plan": lambda db, p: ((_assessed(db),), {}),
    "view_requests": lambda db, p: ((), {"status": RequestStatus.RECEIVED}),
    "view_actions": lambda db, p: ((), {"status": ActionStatus.APPROVED}),
    "view_request": lambda db, p: ((_request(db).id,), {}),
    "view_monitor": lambda db, p: ((), {}),
    "view_action": lambda db, p: ((_pending(db).id,), {}),
    "extract": lambda db, p: ((_request(db).id,), {"extractor": HeuristicExtractor()}),
    "assess": lambda db, p: ((_extracted(db),), {}),
    "decide": lambda db, p: (
        (_pending(db).id,),
        {"expected_version": 1, "decision": ActionStatus.REJECTED},
    ),
    "execute": lambda db, p: (
        (_approved(db).id,),
        {"expected_version": 2, "connectors": Connectors(MockMailbox(), MockTicketSystem())},
    ),
    "resolve": lambda db, p: ((_unknown(db).id,), {"expected_version": 4, "happened": True}),
    "recover_stale": lambda db, p: ((), {}),
    "track": lambda db, p: ((), {"tickets": MockTicketSystem()}),
    "view_queue": lambda db, p: ((), {}),
    "view_audit": lambda db, p: ((), {}),
    "view_recent_audit": lambda db, p: ((), {}),
    "create_principal": lambda db, p: ((), {"name": "new-one", "role": Role.AUDITOR}),
    "issue_key": lambda db, p: ((p["auditor"].principal.id,), {}),
    "revoke_key": lambda db, p: (
        (p["auditor"].key.id,),
        {"expected_version": p["auditor"].key.version},
    ),
    "deactivate_principal": lambda db, p: (
        (p["auditor"].principal.id,),
        {"expected_version": p["auditor"].principal.version},
    ),
    "view_principals": lambda db, p: ((), {}),
    "close_request": lambda db, p: (
        (_closable(db),),
        {"expected_version": 2, "reason": "Duplicate of an earlier request."},
    ),
    "find_principal": lambda db, p: (("auditor-1",), {}),
    "find_api_key": lambda db, p: ((p["auditor"].key.prefix,), {}),
    "issue_enrolment_code": lambda db, p: ((p["auditor"].principal.id,), {}),
    "view_links": lambda db, p: ((), {}),
    "unlink_identity": lambda db, p: ((_linked(db, p).id,), {"expected_version": 1}),
}


def test_every_operation_declares_a_permission():
    """Covers: M2-REQ-04a, M2-REQ-04b"""
    assert PUBLIC_OPERATIONS, "found no operations to check"
    undeclared = [
        n for n, fn in PUBLIC_OPERATIONS.items() if not hasattr(fn, "required_permission")
    ]
    assert undeclared == []


def test_every_operation_has_a_matrix_case():
    """A new operation cannot slip past the matrix below.

    Covers: M2-REQ-04c
    """
    assert set(SETUPS) == set(PUBLIC_OPERATIONS)


def test_no_operation_accepts_an_actor():
    """The actor is always the authenticated principal.

    Covers: M2-REQ-04d
    """
    for name, fn in PUBLIC_OPERATIONS.items():
        params = inspect.signature(fn).parameters
        assert not {"actor", "proposed_by", "decided_by"} & set(params), name


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("operation", sorted(SETUPS))
def test_operation_matrix(db, principals, operation, role):
    """Every operation by every role: allowed exactly where the table says,
    and a refusal writes nothing.

    Covers: M2-REQ-04c, ADR-0001
    """
    fn = PUBLIC_OPERATIONS[operation]
    args, kwargs = SETUPS[operation](db, principals)
    caller = principals[role.value].principal
    allowed = fn.required_permission in ROLE_PERMISSIONS[role]
    if allowed:
        fn(db, caller, *args, **kwargs)
    else:
        before = _dump(db)
        with pytest.raises(PermissionDenied):
            fn(db, caller, *args, **kwargs)
        assert _dump(db) == before


def test_operations_record_the_principal_as_actor(db, principals):
    """Covers: M2-REQ-04d"""
    agent = principals["agent"].principal
    request = ops.ingest(
        db,
        agent,
        source_message_id="<actor@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="t",
    ).request
    action = ops.propose(db, agent, request_id=request.id, kind="create_ticket", payload=TICKET)
    assert action.proposed_by == agent.name
    assert list_audit(db, entity_type="action", entity_id=action.id)[0].actor == agent.name


def test_a_forged_role_is_ignored(db, principals):
    """A hand-built Principal claiming admin is judged by its stored role.

    Covers: M2-REQ-04c
    """
    agent = principals["agent"].principal
    forged = dataclasses.replace(agent, role="admin")
    with pytest.raises(PermissionDenied):
        ops.create_principal(db, forged, name="sneaky", role=Role.ADMIN)


def test_a_forged_name_is_refused(db, principals):
    """Covers: M2-REQ-04d"""
    reviewer = principals["reviewer"].principal
    with pytest.raises(PermissionDenied):
        ops.view_queue(db, dataclasses.replace(reviewer, name="someone-else"))


def test_a_principal_deactivated_after_login_is_refused(db, principals):
    """Covers: M2-REQ-04c, M2-REQ-06"""
    reviewer = principals["reviewer"].principal
    admin = principals["admin"].principal
    ops.deactivate_principal(db, admin, reviewer.id, expected_version=reviewer.version)
    with pytest.raises(PermissionDenied):
        ops.view_queue(db, reviewer)  # the stale object still says active
