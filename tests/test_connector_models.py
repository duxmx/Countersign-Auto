"""Validation at the connector boundary, and the mocks' own extras."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from countersign.connectors import (
    ConnectorError,
    ConnectorRejected,
    ConnectorUnavailable,
    InboundEmail,
    OutboundEmail,
    OutcomeUnknown,
    RejectedMessage,
    TicketDraft,
    UnexpectedResponse,
)
from countersign.connectors.mock import MockMailbox

GOOD = {
    "message_id": "<a@b.example>",
    "sender": "x@corp.example",
    "subject": "s",
    "body": "b",
    "received_at": datetime(2026, 12, 11, tzinfo=UTC),
}


def test_a_naive_timestamp_is_refused():
    """A time without a zone cannot be ordered against the mailbox's.

    Covers: M5-REQ-01c
    """
    with pytest.raises(ValidationError):
        InboundEmail(**{**GOOD, "received_at": datetime(2026, 12, 11)})


@pytest.mark.parametrize(
    "change", [{"message_id": ""}, {"sender": "nobody"}, {"unexpected": "field"}]
)
def test_malformed_inbound_mail_is_refused(change):
    """Covers: M5-REQ-01c"""
    with pytest.raises(ValidationError):
        InboundEmail(**{**GOOD, **change})


@pytest.mark.parametrize("to", [(), ("not-an-address",), ("two words@x.example",)])
def test_outbound_mail_needs_real_recipients(to):
    """Covers: M5-REQ-01c"""
    with pytest.raises(ValidationError):
        OutboundEmail(to=to, subject="s", body="b")


def test_an_idempotency_key_fits_the_ticketing_field():
    """Covers: M5-REQ-03e"""
    TicketDraft(idempotency_key="k" * 100, summary="s", description="d")
    with pytest.raises(ValidationError):
        TicketDraft(idempotency_key="k" * 101, summary="s", description="d")
    with pytest.raises(ValidationError):
        TicketDraft(idempotency_key="", summary="s", description="d")


@pytest.mark.parametrize("key", ["a^ORDERBYnumber", "a b", "a=b", "a/b"])
def test_an_idempotency_key_cannot_rewrite_the_lookup_query(key):
    """Covers: M5-REQ-03e"""
    with pytest.raises(ValidationError):
        TicketDraft(idempotency_key=key, summary="s", description="d")


def test_errors_name_service_and_operation_and_say_if_retrying_helps():
    """Covers: M5-REQ-04a"""
    cases = [
        (ConnectorUnavailable("graph", "send", "timed out", retry_after=5.0), True),
        (ConnectorRejected("graph", "send", "forbidden", status=403), False),
        (OutcomeUnknown("graph", "send", "gateway timeout"), False),
        (UnexpectedResponse("graph", "send", "no id"), False),
    ]
    for error, retryable in cases:
        assert isinstance(error, ConnectorError)
        assert str(error).startswith("graph send: ")
        assert error.retryable is retryable


def test_error_detail_is_cut_short():
    """A service that echoes a large body back cannot flood the message.

    Covers: M5-REQ-04c
    """
    error = UnexpectedResponse("servicenow", "create_ticket", "x" * 10_000)
    assert len(str(error)) < 300


def test_the_mock_reports_rejected_messages():
    """Covers: M5-REQ-07c"""
    rejected = RejectedMessage(source_id="AAMk1", reason="no sender")
    batch = MockMailbox([rejected]).fetch_since(None)
    assert batch.rejected == (rejected,)
    assert batch.emails == ()
