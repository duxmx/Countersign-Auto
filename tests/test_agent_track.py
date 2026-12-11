"""Tracking filed tickets and closing their requests (M6-REQ-06)."""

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
from countersign.db import ActionStatus, get_request, ingest_request, list_audit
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


def filed_ticket(db, agent, reviewer, tickets, n: int = 1):
    """A request planned, its ticket approved and filed; returns (request id, action)."""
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
    _, ticket = ops.plan(db, agent, request_id)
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
