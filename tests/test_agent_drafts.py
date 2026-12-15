"""Payload schemas, and the email and ticket a request is drafted into."""

from __future__ import annotations

import json

import pytest

from countersign.agent.drafts import draft_email, draft_ticket
from countersign.agent.payloads import (
    ActionKind,
    CreateTicketPayload,
    InvalidPayload,
    SendEmailPayload,
    parse_payload,
)
from countersign.connectors import TicketPriority
from countersign.db import ingest_request
from countersign.extraction.facts import VendorFacts
from countersign.risk.policy import Assessment, Tier, assess
from countersign.risk.questionnaire import build_questionnaire
from countersign.risk.store import AssessmentRecord
from countersign.risk.wording import floor_text, signal_label

KNOWN = VendorFacts(
    vendor_name="Acme Labs",
    vendor_website="https://acme.example",
    service_summary="sample analysis",
    data_categories=("health",),
    system_access="write",
    hosting="vendor_cloud",
)
VAGUE = VendorFacts()


@pytest.fixture
def request_row(db):
    return ingest_request(
        db,
        source_message_id="<draft@example.com>",
        sender="scientist@corp.example",
        subject="New CRO for the trial",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="agent",
    ).request


def record_for(facts: VendorFacts) -> AssessmentRecord:
    result = assess(facts)
    return AssessmentRecord(
        request_id=1,
        extraction_id=1,
        assessment=result,
        questionnaire=build_questionnaire(facts, result.tier),
    )


# Payloads ---------------------------------------------------------------------


GOOD = {
    ActionKind.SEND_EMAIL: {"to": ["a@corp.example"], "subject": "s", "body": "b"},
    ActionKind.CREATE_TICKET: {"summary": "s", "description": "d", "priority": "high"},
}


@pytest.mark.parametrize("kind", list(ActionKind))
def test_each_kind_has_a_schema_that_survives_storage(kind):
    """Payloads are stored as JSON; one read back must parse the same.

    Covers: M6-REQ-02a
    """
    parsed = parse_payload(kind, GOOD[kind])
    stored = json.loads(json.dumps(parsed.model_dump(mode="json")))
    assert parse_payload(kind, stored) == parsed


@pytest.mark.parametrize(
    ("kind", "payload", "where"),
    [
        ("delete_vendor", {}, "unknown action kind"),
        (ActionKind.SEND_EMAIL, {"subject": "s", "body": "b"}, "to"),
        (ActionKind.SEND_EMAIL, {"to": [], "subject": "s", "body": "b"}, "to"),
        (ActionKind.SEND_EMAIL, {"to": ["not-an-address"], "subject": "s", "body": "b"}, "address"),
        (ActionKind.SEND_EMAIL, {**GOOD[ActionKind.SEND_EMAIL], "bcc": ["x@y.example"]}, "bcc"),
        (
            ActionKind.CREATE_TICKET,
            {**GOOD[ActionKind.CREATE_TICKET], "priority": "urgent"},
            "priority",
        ),
        (
            ActionKind.CREATE_TICKET,
            {**GOOD[ActionKind.CREATE_TICKET], "summary": "x" * 161},
            "summary",
        ),
    ],
    ids=[
        "unknown-kind",
        "no-recipient",
        "empty-recipients",
        "bad-address",
        "extra-field",
        "bad-priority",
        "long-summary",
    ],
)
def test_a_payload_that_does_not_fit_is_refused_with_the_reason(kind, payload, where):
    """Covers: M6-REQ-02a"""
    with pytest.raises(InvalidPayload, match=where):
        parse_payload(kind, payload)


def test_a_ticket_is_filed_under_the_key_it_is_given():
    """The key itself comes from ``db.ticket_key`` (``test_db_installation``).

    Covers: M6-REQ-04b, ADR-0011
    """
    payload = CreateTicketPayload(summary="s", description="d", priority=TicketPriority.LOW)
    assert payload.to_draft("countersign-0a1b2c3d4e5f-action-42").idempotency_key == (
        "countersign-0a1b2c3d4e5f-action-42"
    )


def test_the_ticket_names_its_requester_for_the_caller(request_row):
    """Covers: M6-REQ-01a"""
    payload = draft_ticket(request_row, KNOWN, record_for(KNOWN))
    assert payload.requester == "scientist@corp.example"
    assert payload.to_draft("k-1").requester_email == "scientist@corp.example"


def test_a_ticket_proposed_before_the_requester_was_kept_still_parses():
    """Proposals already in the database have no requester.

    Covers: M6-REQ-02a
    """
    parsed = parse_payload(ActionKind.CREATE_TICKET, GOOD[ActionKind.CREATE_TICKET])
    assert parsed.requester is None
    assert parsed.to_draft("k-1").requester_email is None


# The email --------------------------------------------------------------------


def test_the_email_goes_to_the_requester_alone(request_row):
    """Covers: M6-REQ-01b"""
    record = record_for(KNOWN)
    email = draft_email(request_row, KNOWN, record)
    assert email.to == ("scientist@corp.example",)
    # Health data with write access: CRITICAL by floor (M4).
    assert record.assessment.tier is Tier.CRITICAL
    assert email.subject == "Vendor risk review: Acme Labs (CRITICAL)"


def test_the_email_gives_the_tier_and_every_reason(request_row):
    """Covers: M6-REQ-01a"""
    record = record_for(KNOWN)
    body = draft_email(request_row, KNOWN, record).body
    tier = record.assessment.tier.value
    assert f"assessed as {tier} risk (score {record.assessment.score}" in body
    for signal in record.assessment.signals:
        # The words the reviewer reads on the decision screen, not enum values.
        assert f"- {signal_label(signal)} (+{signal.points})" in body
    assert "vendor_cloud" not in body


def test_vendor_and_requester_questions_are_separate_and_complete(request_row):
    """Covers: M6-REQ-01b"""
    record = record_for(VAGUE)
    body = draft_email(request_row, VAGUE, record).body
    vendor_at = body.index("Questions for an unnamed vendor:")
    own_at = body.index("Questions for you:")
    assert vendor_at < own_at
    vendor_section, own_section = body[vendor_at:own_at], body[own_at:]
    for q in record.questionnaire.for_audience("vendor"):
        assert q.text in vendor_section
    for q in record.questionnaire.for_audience("requester"):
        assert q.text in own_section
        assert q.text not in vendor_section


def test_nothing_missing_means_no_questions_for_the_requester(request_row):
    """Covers: M6-REQ-01b"""
    body = draft_email(request_row, KNOWN, record_for(KNOWN)).body
    assert "Questions for you:" not in body


def test_a_floor_is_named_in_the_email(request_row):
    """Covers: M6-REQ-01a, ADR-0005"""
    facts = VendorFacts(
        vendor_name="Acme Labs",
        data_categories=("public",),
        system_access="admin",
        hosting="on_premises",
    )
    record = record_for(facts)
    assert record.assessment.floors
    body = draft_email(request_row, facts, record).body
    for floor in record.assessment.floors:
        assert f"- Minimum tier applied: {floor_text(floor)}" in body
    assert "Admin access to company systems is at least HIGH." in body


def test_drafts_are_deterministic(request_row):
    """Covers: M6-REQ-01a, ADR-0005"""
    record = record_for(VAGUE)
    assert draft_email(request_row, VAGUE, record) == draft_email(request_row, VAGUE, record)
    assert draft_ticket(request_row, VAGUE, record) == draft_ticket(request_row, VAGUE, record)


# The ticket -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "priority"),
    [
        (Tier.CRITICAL, TicketPriority.HIGH),
        (Tier.HIGH, TicketPriority.HIGH),
        (Tier.MEDIUM, TicketPriority.MEDIUM),
        (Tier.LOW, TicketPriority.LOW),
    ],
)
def test_ticket_priority_follows_the_tier(request_row, tier, priority):
    """Covers: M6-REQ-01c"""
    record = record_for(KNOWN)
    forced = record.model_copy(
        update={
            "assessment": Assessment(
                score=0, tier=tier, signals=(), floors=(), policy_version="test"
            )
        }
    )
    ticket = draft_ticket(request_row, KNOWN, forced)
    assert ticket.priority is priority
    assert ticket.summary == f"Vendor risk review: Acme Labs [{tier.value}]"


def test_the_ticket_carries_the_rationale_and_the_request(request_row):
    """Covers: M6-REQ-01a"""
    record = record_for(KNOWN)
    description = draft_ticket(request_row, KNOWN, record).description
    assert "Requested by: scientist@corp.example" in description
    # The same reference the dashboard prints, so the two can be matched.
    assert f"(VR-{request_row.id:04d})" in description
    for signal in record.assessment.signals:
        assert signal_label(signal) in description


def test_the_ticket_counts_questions_in_plain_words(request_row):
    """Covers: M6-REQ-01a"""
    record = record_for(VAGUE)
    description = draft_ticket(request_row, VAGUE, record).description
    vendor = len(record.questionnaire.for_audience("vendor"))
    assert f"email to the requester, with {vendor} questions to forward" in description
    assert "question(s)" not in description


def test_the_ticket_does_not_claim_the_questionnaire_was_sent(request_row):
    """The ticket is drafted with the email but decided apart from it, so a
    reviewer can file the ticket and reject the email. A live model run
    found the ticket then said the questionnaire had been emailed.

    Covers: M6-REQ-01a"""
    description = draft_ticket(request_row, KNOWN, record_for(KNOWN)).description
    assert "emailed" not in description
    assert "proposed separately as an email to the requester" in description
    assert "sent only if a reviewer approves it" in description


def test_a_long_vendor_name_still_fits_the_summary(request_row):
    """Covers: M6-REQ-01c"""
    facts = KNOWN.model_copy(update={"vendor_name": "A" * 300})
    summary = draft_ticket(request_row, facts, record_for(KNOWN)).summary
    assert len(summary) == 160
    assert summary.endswith("...")


def test_drafts_validate_as_their_kinds(request_row):
    """Covers: M6-REQ-02a"""
    record = record_for(VAGUE)
    email = draft_email(request_row, VAGUE, record)
    ticket = draft_ticket(request_row, VAGUE, record)
    assert isinstance(parse_payload("send_email", email.model_dump(mode="json")), SendEmailPayload)
    assert isinstance(
        parse_payload("create_ticket", ticket.model_dump(mode="json")), CreateTicketPayload
    )
