"""Planning a request into its two proposals, and proposing with a schema."""

from __future__ import annotations

import pytest

from countersign import operations as ops
from countersign.agent.drafts import draft_email, draft_ticket
from countersign.agent.payloads import InvalidPayload
from countersign.db import (
    ActionStatus,
    ConflictError,
    connect,
    get_request,
    ingest_request,
    list_audit,
    set_request_status,
)
from countersign.db.models import RequestStatus
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import NotAssessedError, assess_request, latest_assessment


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


FACTS = VendorFacts(vendor_name="Acme Labs", data_categories=("personal",), system_access="read")


def received(db, facts: VendorFacts | None = FACTS, *, assess: bool = True) -> int:
    request_id = ingest_request(
        db,
        source_message_id="<plan@example.com>",
        sender="scientist@corp.example",
        subject="New survey tool",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent-1",
    ).request.id
    if facts is not None:
        record_extraction(db, request_id, Extraction(facts=facts, extractor="heuristic"), actor="a")
    if assess:
        assess_request(db, request_id, actor="agent-1")
    return request_id


def count_actions(db) -> int:
    return db.execute("SELECT COUNT(*) FROM proposed_actions").fetchone()[0]


def test_a_request_is_planned_into_an_email_and_a_ticket(db, agent):
    """Covers: M6-REQ-01, M6-REQ-01d"""
    request_id = received(db)
    email, ticket = ops.plan(db, agent, request_id)
    request = get_request(db, request_id)
    record = latest_assessment(db, request_id)
    assert (email.kind, ticket.kind) == ("send_email", "create_ticket")
    assert email.status is ActionStatus.PENDING and ticket.status is ActionStatus.PENDING
    assert email.payload == draft_email(request, FACTS, record).model_dump(mode="json")
    assert ticket.payload == draft_ticket(request, FACTS, record).model_dump(mode="json")
    assert request.status is RequestStatus.IN_REVIEW
    assert email.proposed_by == ticket.proposed_by == agent.name


def test_a_request_is_planned_once(db, agent):
    """Covers: M6-REQ-01d, M6-REQ-07c"""
    request_id = received(db)
    ops.plan(db, agent, request_id)
    with pytest.raises(ConflictError, match="in_review"):
        ops.plan(db, agent, request_id)
    assert count_actions(db) == 2


def test_planning_is_one_transaction(db, agent, monkeypatch, tmp_path):
    """Another agent, on its own connection, plans the request after we read
    it and before we write. Our status change conflicts, and our two
    proposals roll back with it.

    Covers: M6-REQ-01d, ADR-0003
    """
    request_id = received(db)
    real_draft = ops.draft_ticket

    def other_agent_moves_first(request, facts, record):
        other = connect(tmp_path / "countersign.db")
        try:
            current = get_request(other, request_id)
            set_request_status(
                other,
                request_id,
                expected_version=current.version,
                status=RequestStatus.IN_REVIEW,
                actor="agent-2",
            )
        finally:
            other.close()
        return real_draft(request, facts, record)

    monkeypatch.setattr(ops, "draft_ticket", other_agent_moves_first)
    with pytest.raises(ConflictError, match="version"):
        ops.plan(db, agent, request_id)
    assert count_actions(db) == 0
    assert (
        db.execute("SELECT COUNT(*) FROM audit_log WHERE entity_type = 'action'").fetchone()[0] == 0
    )
    assert list_audit(db, entity_type="request", entity_id=request_id)[-1].actor == "agent-2"


def test_an_unassessed_request_cannot_be_planned(db, agent):
    """Covers: M6-REQ-01"""
    request_id = received(db, assess=False)
    with pytest.raises(NotAssessedError):
        ops.plan(db, agent, request_id)
    assert count_actions(db) == 0


def test_the_drafts_use_the_facts_that_were_assessed(db, agent):
    """A newer extraction that was never assessed does not leak into the
    email: the tier and the vendor name must describe the same facts.

    Covers: M6-REQ-01a, ADR-0005
    """
    request_id = received(db)
    newer = FACTS.model_copy(update={"vendor_name": "Other Corp"})
    record_extraction(db, request_id, Extraction(facts=newer, extractor="heuristic"), actor="a")
    email, _ = ops.plan(db, agent, request_id)
    assert "Acme Labs" in email.payload["subject"]
    assert "Other Corp" not in email.payload["body"]


def test_propose_refuses_a_payload_that_does_not_fit(db, agent):
    """Covers: M6-REQ-02a"""
    request_id = received(db)
    with pytest.raises(InvalidPayload):
        ops.propose(db, agent, request_id=request_id, kind="send_email", payload={"to": []})
    with pytest.raises(InvalidPayload, match="unknown action kind"):
        ops.propose(db, agent, request_id=request_id, kind="wire_money", payload={})
    assert count_actions(db) == 0


def test_propose_stores_the_validated_form(db, agent):
    """Covers: M6-REQ-02a, ADR-0012"""
    request_id = received(db)
    action = ops.propose(
        db,
        agent,
        request_id=request_id,
        kind="send_email",
        payload={"to": ("a@corp.example",), "subject": "s", "body": "b"},
    )
    assert action.payload == {"to": ["a@corp.example"], "subject": "s", "body": "b"}


def test_requests_and_actions_can_be_viewed_by_status(db, agent):
    """Covers: M6-REQ-07a"""
    request_id = received(db)
    assert [r.id for r in ops.view_requests(db, agent, status=RequestStatus.RECEIVED)] == [
        request_id
    ]
    ops.plan(db, agent, request_id)
    assert ops.view_requests(db, agent, status=RequestStatus.RECEIVED) == []
    assert len(ops.view_actions(db, agent, status=ActionStatus.PENDING)) == 2
