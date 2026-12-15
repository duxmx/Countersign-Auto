"""The agent end to end, over the twelve sample emails (M6-REQ-07).

The mailbox and ticketing system are the mocks; the reviewer is the
reviewer principal acting through the operations layer, standing in for a
person at the dashboard (M8).
"""

from __future__ import annotations

import pytest
from fakes.inbox import SAMPLES, sample_inbox

from countersign import operations as ops
from countersign.agent.runner import Agent
from countersign.auth import PermissionDenied
from countersign.connectors import ConnectorUnavailable, TicketStatus
from countersign.connectors.mock import MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.db import ActionStatus
from countersign.db.models import RequestStatus
from countersign.extraction.heuristic import HeuristicExtractor


@pytest.fixture
def agent_principal(principals):
    return principals["agent"].principal


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


@pytest.fixture
def connectors() -> Connectors:
    return Connectors(mailbox=sample_inbox(), tickets=MockTicketSystem())


@pytest.fixture
def agent(db, agent_principal, connectors) -> Agent:
    return Agent(db, agent_principal, connectors, HeuristicExtractor())


def count(db, table: str) -> int:
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def approve_all(db, reviewer) -> None:
    for action in ops.view_queue(db, reviewer):
        ops.decide(
            db, reviewer, action.id, expected_version=action.version, decision=ActionStatus.APPROVED
        )


def test_ingest_twice_creates_no_duplicates(db, agent):
    """Twelve samples and one resend, run twice: twelve requests, each
    planned once into two proposals.

    Covers: M6-REQ-07c, M6-REQ-07d, ADR-0002
    """
    first = agent.run_once()
    second = agent.run_once()
    assert len(first.polled.new) == 12
    assert first.polled.repeats == 1
    assert second.polled.new == ()
    assert len(first.planned) == 12 and second.planned == []
    assert count(db, "vendor_requests") == 12
    assert count(db, "proposed_actions") == 24
    assert first.problems == [] and second.problems == []


def test_nothing_is_sent_until_a_reviewer_approves(db, agent, connectors):
    """Covers: M6-REQ-07d, M6-REQ-03a, ADR-0001"""
    agent.run_once()
    agent.run_once()
    assert connectors.mailbox.sent == []
    assert connectors.tickets.count() == 0
    statuses = {r[0] for r in db.execute("SELECT status FROM proposed_actions")}
    assert statuses == {"pending"}


def test_each_approved_action_is_sent_once(db, agent, connectors, reviewer):
    """Covers: M6-REQ-07c, M6-REQ-07d, ADR-0012"""
    agent.run_once()
    approve_all(db, reviewer)
    report = agent.run_once()
    agent.run_once()
    assert len(report.executed) == 24
    assert {a.status for a in report.executed} == {ActionStatus.EXECUTED}
    assert len(connectors.mailbox.sent) == 12
    assert connectors.tickets.count() == 12
    recipients = sorted(m.to[0] for m in connectors.mailbox.sent)
    assert recipients == sorted(s["email"]["sender"] for s in SAMPLES)


def test_every_tier_reaches_the_reviewer(db, agent, reviewer):
    """The sample set spans all four tiers (M4); each shows in a subject.

    Covers: M6-REQ-07d, JD-R1
    """
    agent.run_once()
    subjects = [
        a.payload["subject"] for a in ops.view_queue(db, reviewer) if a.kind == "send_email"
    ]
    for tier in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        assert any(s.endswith(f"({tier})") for s in subjects), tier


def test_a_rejected_email_is_never_sent_while_its_ticket_is(db, agent, connectors, reviewer):
    """Covers: M6-REQ-03a"""
    agent.run_once()
    for action in ops.view_queue(db, reviewer):
        decision = ActionStatus.REJECTED if action.kind == "send_email" else ActionStatus.APPROVED
        ops.decide(db, reviewer, action.id, expected_version=action.version, decision=decision)
    agent.run_once()
    assert connectors.mailbox.sent == []
    assert connectors.tickets.count() == 12


def test_finished_tickets_close_their_requests(db, agent, connectors, reviewer, agent_principal):
    """Covers: M6-REQ-06a, M6-REQ-07a"""
    agent.run_once()
    approve_all(db, reviewer)
    agent.run_once()
    filed = ops.view_actions(db, agent_principal, status=ActionStatus.EXECUTED)
    tickets = [a for a in filed if a.kind == "create_ticket"]
    for action in tickets[:5]:
        connectors.tickets.set_status(action.result["ticket_id"], TicketStatus.RESOLVED)
    report = agent.run_once()
    assert report.summary()["closed"] == 5
    assert len(ops.view_requests(db, agent_principal, status=RequestStatus.CLOSED)) == 5
    assert len(ops.view_requests(db, agent_principal, status=RequestStatus.IN_REVIEW)) == 7


def test_a_finished_ticket_with_its_email_pending_is_held(
    db, agent, connectors, reviewer, agent_principal
):
    """Covers: M6-REQ-06a, M6-REQ-07a, ADR-0019"""
    agent.run_once()
    for action in ops.view_queue(db, reviewer):
        if action.kind == "create_ticket":
            ops.decide(
                db,
                reviewer,
                action.id,
                expected_version=action.version,
                decision=ActionStatus.APPROVED,
            )
    agent.run_once()
    filed = ops.view_actions(db, agent_principal, status=ActionStatus.EXECUTED)
    for action in filed[:5]:
        connectors.tickets.set_status(action.result["ticket_id"], TicketStatus.RESOLVED)
    summary = agent.run_once().summary()
    assert (summary["closed"], summary["held"]) == (0, 5)
    assert ops.view_requests(db, agent_principal, status=RequestStatus.CLOSED) == []
    assert connectors.mailbox.sent == []


def test_a_mailbox_outage_does_not_stop_the_rest_of_the_run(db, agent, connectors, reviewer):
    """Covers: M6-REQ-07b"""
    agent.run_once()
    approve_all(db, reviewer)

    def down(since):
        raise ConnectorUnavailable("mock-mail", "fetch_mail", "mail server down")

    connectors.mailbox.fetch_since = down
    report = agent.run_once()
    assert report.problems == ["poll: mock-mail fetch_mail: mail server down"]
    assert connectors.tickets.count() == 12  # execution still ran


def test_the_report_counts_what_happened(db, agent, reviewer):
    """Covers: M6-REQ-07a"""
    first = agent.run_once().summary()
    assert first == {
        "new_requests": 12,
        "planned": 12,
        "recovered": 0,
        "executed": 0,
        "failed": 0,
        "unknown": 0,
        "released": 0,
        "closed": 0,
        "held": 0,
        "problems": 0,
    }
    approve_all(db, reviewer)
    assert agent.run_once().summary()["executed"] == 24


def test_the_agent_holds_no_more_than_its_role(db, principals, connectors):
    """Run as a reviewer, the agent is refused at its first step: it acts
    only through the guarded operations.

    Covers: M6-REQ-07a, ADR-0001
    """
    as_reviewer = Agent(db, principals["reviewer"].principal, connectors, HeuristicExtractor())
    with pytest.raises(PermissionDenied):
        as_reviewer.run_once()
    assert count(db, "vendor_requests") == 0
