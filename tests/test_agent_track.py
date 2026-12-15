"""Tracking filed tickets and closing their requests (M6-REQ-06, ADR-0019)."""

from __future__ import annotations

import pytest
from fakes.servicenow import FakeServiceNow
from fakes.wiring import http_service

from countersign import operations as ops
from countersign.auth import ROLE_PERMISSIONS, Permission, Role
from countersign.connectors import ConnectorUnavailable, TicketStatus
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.connectors.servicenow import ServiceNowTicketSystem
from countersign.db import (
    ActionStatus,
    Outcome,
    claim_action,
    decide_action,
    finish_action,
    get_request,
    ingest_request,
    list_audit,
)
from countersign.db.models import RequestStatus
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


def filed_ticket(db, agent, reviewer, tickets, n: int = 1, *, email: str = "rejected"):
    """A request planned, its ticket approved and filed, and its email left in
    ``email``; returns (request id, ticket action)."""
    request_id = ingest_request(
        db,
        source_message_id=f"<track-{n}@example.com>",
        sender="scientist@corp.example",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request.id
    facts = VendorFacts(vendor_name="Acme Labs")
    record_extraction(db, request_id, Extraction(facts=facts, extractor="heuristic"), actor="a")
    assess_request(db, request_id, actor="agent-1")
    first, ticket = ops.plan(db, agent, request_id)
    put_in(db, first, email)
    approved = ops.decide(
        db, reviewer, ticket.id, expected_version=1, decision=ActionStatus.APPROVED
    )
    done = ops.execute(
        db,
        agent,
        ticket.id,
        expected_version=approved.version,
        connectors=Connectors(MockMailbox(), tickets),
    )
    assert done.status is ActionStatus.EXECUTED
    return request_id, done


def put_in(db, action, status: str) -> None:
    """Move a pending proposal to ``status`` the way the system would."""
    if status == "pending":
        return
    decision = ActionStatus.REJECTED if status == "rejected" else ActionStatus.APPROVED
    action = decide_action(
        db, action.id, expected_version=action.version, decision=decision, decided_by="reviewer-1"
    )
    if status in ("rejected", "approved"):
        return
    action = claim_action(db, action.id, expected_version=action.version, actor="agent-1")
    if status == "executing":
        return
    outcome = {"executed": Outcome.EXECUTED, "failed": Outcome.FAILED}.get(status, Outcome.UNKNOWN)
    finish_action(db, action.id, expected_version=action.version, outcome=outcome, actor="a")


def email_of(db, reviewer, request_id):
    (email,) = [
        a for a in ops.view_request(db, reviewer, request_id).actions if a.kind == "send_email"
    ]
    return email


def test_an_open_ticket_changes_nothing(db, agent, reviewer):
    """Covers: M6-REQ-06a"""
    tickets = MockTicketSystem()
    request_id, _ = filed_ticket(db, agent, reviewer, tickets)
    before = len(list_audit(db))
    report = ops.track(db, agent, tickets=tickets)
    (seen,) = report.tickets
    assert seen.status is TicketStatus.NEW
    assert not seen.request_closed
    assert get_request(db, request_id).status is RequestStatus.IN_REVIEW
    assert len(list_audit(db)) == before


@pytest.mark.parametrize(
    "status", [TicketStatus.RESOLVED, TicketStatus.CLOSED, TicketStatus.CANCELLED]
)
def test_a_finished_ticket_closes_its_request(db, agent, reviewer, status):
    """Covers: M6-REQ-06a, ADR-0004"""
    tickets = MockTicketSystem()
    request_id, action = filed_ticket(db, agent, reviewer, tickets)
    tickets.set_status(action.result["ticket_id"], status)
    (seen,) = ops.track(db, agent, tickets=tickets).tickets
    assert seen.request_closed
    assert get_request(db, request_id).status is RequestStatus.CLOSED
    entry = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert entry.detail["status"] == "closed"
    assert entry.detail["ticket_status"] == status.value
    assert entry.detail["ticket"] == action.result["ticket_number"]
    # Closed requests are not read again.
    assert ops.track(db, agent, tickets=tickets).tickets == ()


@pytest.mark.parametrize("open_status", ["pending", "approved", "executing", "unknown"])
def test_a_finished_ticket_waits_for_open_proposals(db, agent, reviewer, open_status):
    """A pending email could still be approved, and an approved one would
    still be sent, about a case the record calls closed. Found in the MCP
    run with live ServiceNow (docs/mcp-live-run.md).

    Covers: M6-REQ-06a, ADR-0019
    """
    tickets = MockTicketSystem()
    request_id, action = filed_ticket(db, agent, reviewer, tickets, email=open_status)
    email = email_of(db, reviewer, request_id)
    tickets.set_status(action.result["ticket_id"], TicketStatus.RESOLVED)
    before = len(list_audit(db))
    (seen,) = ops.track(db, agent, tickets=tickets).tickets
    assert seen.status is TicketStatus.RESOLVED
    assert not seen.request_closed
    assert seen.waiting_on == (email.id,)
    assert get_request(db, request_id).status is RequestStatus.IN_REVIEW
    assert len(list_audit(db)) == before


def test_the_request_closes_once_the_open_proposals_are_settled(db, agent, reviewer):
    """Covers: M6-REQ-06a, ADR-0019"""
    tickets = MockTicketSystem()
    request_id, action = filed_ticket(db, agent, reviewer, tickets, email="pending")
    tickets.set_status(action.result["ticket_id"], TicketStatus.RESOLVED)
    assert not ops.track(db, agent, tickets=tickets).tickets[0].request_closed
    email = email_of(db, reviewer, request_id)
    ops.decide(
        db, reviewer, email.id, expected_version=email.version, decision=ActionStatus.REJECTED
    )
    (seen,) = ops.track(db, agent, tickets=tickets).tickets
    assert seen.request_closed
    assert seen.waiting_on == ()
    assert get_request(db, request_id).status is RequestStatus.CLOSED


@pytest.mark.parametrize("finished", ["rejected", "executed", "failed"])
def test_finished_proposals_do_not_hold_a_request_open(db, agent, reviewer, finished):
    """Covers: M6-REQ-06a, ADR-0019"""
    tickets = MockTicketSystem()
    request_id, action = filed_ticket(db, agent, reviewer, tickets, email=finished)
    tickets.set_status(action.result["ticket_id"], TicketStatus.CLOSED)
    assert ops.track(db, agent, tickets=tickets).tickets[0].request_closed
    assert get_request(db, request_id).status is RequestStatus.CLOSED


def test_tracking_reads_servicenow_state(db, agent, reviewer):
    """Covers: M6-REQ-06a, M5-REQ-06a"""
    fake = FakeServiceNow()
    tickets = ServiceNowTicketSystem(
        http_service(
            "servicenow", fake, base_url=fake.instance, auth=(fake.username, fake.password)
        )
    )
    request_id, action = filed_ticket(db, agent, reviewer, tickets)
    fake.set_state(action.result["ticket_id"], "6")  # resolved
    ops.track(db, agent, tickets=tickets)
    assert get_request(db, request_id).status is RequestStatus.CLOSED


def test_a_ticket_filed_elsewhere_is_skipped_not_misread(db, agent, reviewer):
    """A ticket filed in the mock means nothing to ServiceNow, and the
    reverse; asking the wrong system would report it missing.

    Covers: M6-REQ-06a
    """
    filed_ticket(db, agent, reviewer, MockTicketSystem())
    fake = FakeServiceNow()
    live = ServiceNowTicketSystem(http_service("servicenow", fake, base_url=fake.instance))
    report = ops.track(db, agent, tickets=live)
    assert report.tickets == ()
    ((_, why),) = report.skipped
    assert "filed in mock-tickets, not servicenow" in why
    assert fake.requests == []


def test_one_unreadable_ticket_does_not_stop_the_others(db, agent, reviewer):
    """Covers: M6-REQ-06a, M6-REQ-07b"""

    class Flaky(MockTicketSystem):
        def get_ticket(self, ticket_id):
            if ticket_id == self.broken:
                raise ConnectorUnavailable(self.service, "get_ticket", "down")
            return super().get_ticket(ticket_id)

    tickets = Flaky()
    _, first = filed_ticket(db, agent, reviewer, tickets, n=1)
    second_request, second = filed_ticket(db, agent, reviewer, tickets, n=2)
    tickets.broken = first.result["ticket_id"]
    tickets.set_status(second.result["ticket_id"], TicketStatus.CLOSED)
    report = ops.track(db, agent, tickets=tickets)
    assert [t.action_id for t in report.tickets] == [second.id]
    assert report.skipped[0][0] == first.id
    assert get_request(db, second_request).status is RequestStatus.CLOSED


def test_only_the_agent_tracks():
    """Covers: M6-REQ-06b"""
    holders = [role for role in Role if Permission.REQUEST_TRACK in ROLE_PERMISSIONS[role]]
    assert holders == [Role.AGENT]
