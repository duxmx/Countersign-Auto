"""Polling the inbox: each message becomes exactly one request (ADR-0002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fakes.graph import FakeGraph
from fakes.wiring import http_service

from countersign import operations as ops
from countersign.connectors import (
    ConnectorUnavailable,
    InboundEmail,
    MailBatch,
    RejectedMessage,
)
from countersign.connectors.graph import GraphMailbox
from countersign.connectors.mock import MockMailbox
from countersign.db import ingest_request, latest_received_at, list_audit

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def email(n: int, minutes: int = 0) -> InboundEmail:
    return InboundEmail(
        message_id=f"<poll-{n}@mail.example>",
        sender=f"requester{n}@corp.example",
        subject=f"New vendor {n}",
        body="Please onboard Acme Labs.",
        received_at=T0 + timedelta(minutes=minutes),
    )


def count_requests(db) -> int:
    return db.execute("SELECT COUNT(*) FROM vendor_requests").fetchone()[0]


class SpyMailbox(MockMailbox):
    """Records the ``since`` of every fetch."""

    def __init__(self, *messages) -> None:
        super().__init__(messages)
        self.asked: list[datetime | None] = []

    def fetch_since(self, since):
        self.asked.append(since)
        return super().fetch_since(since)


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


def test_polling_twice_ingests_each_message_once(db, agent):
    """Covers: M5-REQ-07a, M5-REQ-07b, ADR-0002"""
    box = SpyMailbox(email(1, 0), email(2, 5))
    first = ops.poll_inbox(db, agent, mailbox=box)
    second = ops.poll_inbox(db, agent, mailbox=box)
    assert len(first.new) == 2
    assert first.repeats == 0
    # The second poll starts at the newest message, inclusive: it comes back
    # and is recognised as a repeat.
    assert second.new == ()
    assert second.repeats == 1
    assert count_requests(db) == 2
    assert box.asked == [None, T0 + timedelta(minutes=5)]


def test_a_message_delivered_twice_is_one_request(db, agent):
    """Covers: M5-REQ-07b, ADR-0002"""
    box = MockMailbox([email(1, 0), email(1, 0)])
    result = ops.poll_inbox(db, agent, mailbox=box)
    assert len(result.new) == 1
    assert result.repeats == 1
    assert count_requests(db) == 1


def test_each_new_request_is_audited_under_the_agent(db, agent):
    """Covers: M5-REQ-07a, ADR-0004"""
    result = ops.poll_inbox(db, agent, mailbox=MockMailbox([email(1)]))
    (entry,) = list_audit(db, entity_type="request", entity_id=result.new[0])
    assert entry.actor == agent.name


def test_received_times_are_stored_in_utc(db, agent):
    """So stored times sort in time order for the next poll.

    Covers: M5-REQ-07a
    """
    sydney = timezone(timedelta(hours=11))
    message = email(1).model_copy(
        update={"received_at": datetime(2026, 12, 11, 20, 0, tzinfo=sydney)}
    )
    ops.poll_inbox(db, agent, mailbox=MockMailbox([message]))
    stored = db.execute("SELECT received_at FROM vendor_requests").fetchone()[0]
    assert stored == "2026-12-11T09:00:00+00:00"
    assert latest_received_at(db) == T0


def test_rejected_messages_are_reported_logged_and_do_not_stop_the_batch(db, agent, caplog):
    """Covers: M5-REQ-07c"""
    bad = RejectedMessage(source_id="AAMk-bad", reason="from: Field required")
    box = MockMailbox([email(1), bad, email(2, 1)])
    with caplog.at_level("INFO", logger="countersign.operations"):
        result = ops.poll_inbox(db, agent, mailbox=box)
    assert len(result.new) == 2
    assert result.rejected == (bad,)
    (logged,) = [r for r in caplog.records if r.getMessage() == "mail message rejected"]
    assert logged.levelname == "ERROR"
    assert logged.source_id == "AAMk-bad"
    summary = next(r for r in caplog.records if r.getMessage() == "inbox polled")
    assert (summary.new, summary.repeats, summary.rejected) == (2, 0, 1)


def test_a_mailbox_failure_writes_nothing(db, agent):
    """Covers: M5-REQ-07a, M5-REQ-04a"""

    class Down(MockMailbox):
        def fetch_since(self, since) -> MailBatch:
            raise ConnectorUnavailable("graph", "fetch_mail", "no attempts left")

    with pytest.raises(ConnectorUnavailable):
        ops.poll_inbox(db, agent, mailbox=Down())
    assert count_requests(db) == 0


def test_an_unreadable_stored_time_means_fetch_everything(db, agent):
    """Slower, never lossy: ingestion ignores what it already has.

    Covers: M5-REQ-07b
    """
    ingest_request(
        db,
        source_message_id="<manual@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-13-45T99:00:00",
        actor="agent-1",
    )
    box = SpyMailbox(email(1))
    ops.poll_inbox(db, agent, mailbox=box)
    assert box.asked == [None]


def test_times_that_are_not_iso_are_ignored_by_the_cursor(db):
    """Covers: M5-REQ-07b"""
    ingest_request(
        db,
        source_message_id="<odd@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="yesterday",
        actor="agent-1",
    )
    assert latest_received_at(db) is None


def test_polling_graph_end_to_end(db, agent):
    """The live Graph connector, against its emulator, through the operation:
    the second poll asks Graph only for mail from the newest stored time.

    Covers: M5-REQ-06b, M5-REQ-07a, M5-REQ-07b
    """
    fake = FakeGraph()
    box = GraphMailbox(
        http_service("graph", fake),
        tenant_id=fake.tenant_id,
        client_id=fake.client_id,
        client_secret=fake.client_secret,
        mailbox=fake.mailbox,
    )
    fake.deliver(email(1, 0))
    fake.deliver(email(2, 5))
    assert len(ops.poll_inbox(db, agent, mailbox=box).new) == 2
    fake.deliver(email(3, 9))
    result = ops.poll_inbox(db, agent, mailbox=box)
    assert (len(result.new), result.repeats) == (1, 1)
    listing = [r for r in fake.requests if r.url.host == "graph.microsoft.com"][-1]
    assert listing.url.params["$filter"] == "receivedDateTime ge 2026-12-11T09:05:00Z"
    assert count_requests(db) == 3
