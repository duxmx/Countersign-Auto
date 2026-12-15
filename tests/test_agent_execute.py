"""Executing approved actions: the gate, the claim, and every outcome."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fakes.servicenow import FakeServiceNow
from fakes.wiring import http_service

from countersign import operations as ops
from countersign.agent import executor as executor_module
from countersign.agent.payloads import InvalidPayload
from countersign.connectors import (
    ConnectorRejected,
    ConnectorUnavailable,
    OutboundEmail,
    OutcomeUnknown,
    UnexpectedResponse,
)
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.connectors.servicenow import ServiceNowTicketSystem
from countersign.db import (
    ActionStatus,
    ConflictError,
    get_action,
    ingest_request,
    list_audit,
    ticket_key,
)
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


@pytest.fixture
def planned(db, agent):
    """A request planned into (email, ticket), both pending."""
    request_id = ingest_request(
        db,
        source_message_id="<exec@example.com>",
        sender="scientist@corp.example",
        subject="New survey tool",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request.id
    facts = VendorFacts(vendor_name="Acme Labs", data_categories=("personal",))
    record_extraction(db, request_id, Extraction(facts=facts, extractor="heuristic"), actor="a")
    assess_request(db, request_id, actor="agent-1")
    return ops.plan(db, agent, request_id)


def approve(db, reviewer, action):
    return ops.decide(
        db, reviewer, action.id, expected_version=action.version, decision=ActionStatus.APPROVED
    )


class Recording(MockMailbox):
    """A mailbox that fails with ``error`` on send, after recording the call."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.error = error
        self.attempts: list[OutboundEmail] = []

    def send(self, email: OutboundEmail) -> None:
        self.attempts.append(email)
        if self.error is not None:
            raise self.error
        super().send(email)


def mock_connectors(mailbox=None) -> Connectors:
    return Connectors(mailbox=mailbox or Recording(), tickets=MockTicketSystem())


# The gate ---------------------------------------------------------------------


@pytest.mark.parametrize("decision", [None, ActionStatus.REJECTED])
def test_nothing_reaches_a_connector_without_approval(db, agent, reviewer, planned, decision):
    """Covers: M6-REQ-03a, ADR-0001"""
    email, ticket = planned
    if decision is not None:
        email = ops.decide(db, reviewer, email.id, expected_version=1, decision=decision)
        ticket = ops.decide(db, reviewer, ticket.id, expected_version=1, decision=decision)
    connectors = mock_connectors()
    for action in (email, ticket):
        with pytest.raises(ConflictError):
            ops.execute(
                db, agent, action.id, expected_version=action.version, connectors=connectors
            )
    assert connectors.mailbox.attempts == []
    assert connectors.tickets.count() == 0


def test_executor_sends_the_approved_payload_verbatim(db, agent, reviewer, planned):
    """Covers: M6-REQ-02c, ADR-0012"""
    email, _ = planned
    approved = approve(db, reviewer, email)
    connectors = mock_connectors()
    done = ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=connectors
    )
    (sent,) = connectors.mailbox.sent
    assert sent == OutboundEmail(**approved.payload)
    assert done.status is ActionStatus.EXECUTED
    assert done.result == {"service": "mock-mail", "sent_to": ["scientist@corp.example"]}


def test_two_executors_one_send(db, agent, reviewer, planned):
    """Both read the same approval; only the first claim acts.

    Covers: M6-REQ-04a, ADR-0012
    """
    email, _ = planned
    approved = approve(db, reviewer, email)
    connectors = mock_connectors()
    ops.execute(db, agent, email.id, expected_version=approved.version, connectors=connectors)
    with pytest.raises(ConflictError):
        ops.execute(db, agent, email.id, expected_version=approved.version, connectors=connectors)
    assert len(connectors.mailbox.attempts) == 1


# Outcomes ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ConnectorRejected("graph", "send_mail", "forbidden", status=403), ActionStatus.FAILED),
        (ConnectorUnavailable("graph", "send_mail", "down", retry_after=60), ActionStatus.APPROVED),
        (OutcomeUnknown("graph", "send_mail", "HTTP 504"), ActionStatus.UNKNOWN),
        (UnexpectedResponse("graph", "send_mail", "odd reply"), ActionStatus.UNKNOWN),
    ],
    ids=["rejected", "unavailable", "unknown", "unexpected"],
)
def test_each_connector_error_leads_to_its_status(db, agent, reviewer, planned, error, status):
    """Covers: M6-REQ-04b, ADR-0011"""
    email, _ = planned
    approved = approve(db, reviewer, email)
    connectors = mock_connectors(Recording(error))
    done = ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=connectors
    )
    assert done.status is status
    assert str(error.detail) in done.outcome_detail
    if status is ActionStatus.APPROVED:
        assert done.claimed_by is None
        assert "asked to wait 60s" in done.outcome_detail


def test_an_unavailable_service_is_tried_again_on_the_next_run(db, agent, reviewer, planned):
    """Covers: M6-REQ-04b"""
    email, _ = planned
    approved = approve(db, reviewer, email)
    mailbox = Recording(ConnectorUnavailable("graph", "send_mail", "down"))
    connectors = mock_connectors(mailbox)
    released = ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=connectors
    )
    mailbox.error = None
    done = ops.execute(
        db, agent, email.id, expected_version=released.version, connectors=connectors
    )
    assert done.status is ActionStatus.EXECUTED
    assert len(mailbox.sent) == 1


def test_a_payload_that_no_longer_fits_fails_without_calling_out(
    db, agent, reviewer, planned, monkeypatch
):
    """Covers: M6-REQ-02a"""
    email, _ = planned
    approved = approve(db, reviewer, email)

    def tightened(kind, payload):
        raise InvalidPayload("send_email payload, to: domain no longer allowed")

    monkeypatch.setattr(executor_module, "parse_payload", tightened)
    connectors = mock_connectors()
    done = ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=connectors
    )
    assert done.status is ActionStatus.FAILED
    assert "no longer allowed" in done.outcome_detail
    assert connectors.mailbox.attempts == []


def test_our_own_bug_leaves_the_claim_for_recovery(db, agent, reviewer, planned):
    """A bug is not caught as an outcome. The claim stays, and recovery later
    moves it to unknown, since the call might have gone out first.

    Covers: M6-REQ-04c, ADR-0012
    """
    email, _ = planned
    approved = approve(db, reviewer, email)
    connectors = mock_connectors(Recording(TypeError("bug in our code")))
    with pytest.raises(TypeError):
        ops.execute(db, agent, email.id, expected_version=approved.version, connectors=connectors)
    assert get_action(db, email.id).status is ActionStatus.EXECUTING
    assert ops.recover_stale(db, agent) == []  # too recent to be stale
    later = datetime.now(UTC) + timedelta(minutes=16)
    (recovered,) = ops.recover_stale(db, agent, now=later)
    assert recovered.status is ActionStatus.UNKNOWN


# Tickets ----------------------------------------------------------------------


def servicenow(fake: FakeServiceNow) -> ServiceNowTicketSystem:
    return ServiceNowTicketSystem(
        http_service(
            "servicenow", fake, base_url=fake.instance, auth=(fake.username, fake.password)
        )
    )


def test_an_approved_ticket_is_filed_and_its_number_kept(db, agent, reviewer, planned):
    """Covers: M6-REQ-04b, M6-REQ-02c"""
    _, ticket = planned
    approved = approve(db, reviewer, ticket)
    fake = FakeServiceNow()
    connectors = Connectors(mailbox=Recording(), tickets=servicenow(fake))
    done = ops.execute(
        db, agent, ticket.id, expected_version=approved.version, connectors=connectors
    )
    (record,) = fake.records.values()
    assert done.status is ActionStatus.EXECUTED
    assert done.result["ticket_number"] == record["number"]
    assert record["correlation_id"] == ticket_key(db, ticket.id)
    assert record["short_description"] == approved.payload["summary"]
    assert record["description"] == approved.payload["description"]


def test_the_requester_is_the_filed_incidents_caller(db, agent, reviewer, planned):
    """Covers: M6-REQ-04b, M5-REQ-06a"""
    _, ticket = planned
    approved = approve(db, reviewer, ticket)
    fake = FakeServiceNow()
    scientist = fake.add_user("scientist", email="scientist@corp.example")
    connectors = Connectors(mailbox=Recording(), tickets=servicenow(fake))
    ops.execute(db, agent, ticket.id, expected_version=approved.version, connectors=connectors)
    (record,) = fake.records.values()
    assert record["caller_id"] == scientist


def test_a_released_ticket_is_not_filed_twice(db, agent, reviewer, planned):
    """ServiceNow filed the ticket, then the answer and every lookup failed:
    the action is released, and the next run finds the ticket by its key.

    Covers: M6-REQ-04b, ADR-0011
    """
    _, ticket = planned
    approved = approve(db, reviewer, ticket)
    fake = FakeServiceNow()
    fake.failures.add(None, method="GET")  # the lookup before filing gets through
    fake.failures.add(None, method="GET")  # and so does the caller's
    fake.failures.add(504, method="POST", after_acting=True)
    fake.failures.add(httpx2.ConnectError, method="GET", times=4)
    connectors = Connectors(mailbox=Recording(), tickets=servicenow(fake))
    released = ops.execute(
        db, agent, ticket.id, expected_version=approved.version, connectors=connectors
    )
    assert released.status is ActionStatus.APPROVED
    assert fake.count() == 1
    done = ops.execute(
        db, agent, ticket.id, expected_version=released.version, connectors=connectors
    )
    assert done.status is ActionStatus.EXECUTED
    assert fake.count() == 1


# Settling unknowns, and the trail ---------------------------------------------


def test_a_reviewer_settles_an_unknown_send(db, agent, reviewer, planned):
    """Covers: M6-REQ-05a"""
    email, _ = planned
    approved = approve(db, reviewer, email)
    connectors = mock_connectors(Recording(OutcomeUnknown("graph", "send_mail", "HTTP 504")))
    unknown = ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=connectors
    )
    settled = ops.resolve(
        db,
        reviewer,
        email.id,
        expected_version=unknown.version,
        happened=True,
        note="found it in the sent folder",
    )
    assert settled.status is ActionStatus.EXECUTED
    assert len(connectors.mailbox.attempts) == 1


def test_the_audit_trail_tells_the_whole_story(db, agent, reviewer, planned):
    """Covers: M6-REQ-05b, ADR-0004"""
    email, _ = planned
    approved = approve(db, reviewer, email)
    ops.execute(
        db, agent, email.id, expected_version=approved.version, connectors=mock_connectors()
    )
    trail = [(e.action, e.actor) for e in list_audit(db, entity_type="action", entity_id=email.id)]
    assert trail == [
        ("action.proposed", "agent-1"),
        ("action.approved", "reviewer-1"),
        ("action.claimed", "agent-1"),
        ("action.executed", "agent-1"),
    ]
