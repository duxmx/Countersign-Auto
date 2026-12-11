"""One contract, every implementation (M5-REQ-01d).

Each backend is wrapped in a harness that can act as the outside world:
deliver a message into the mailbox, see what was sent, move a ticket on.
The tests then use only the connector interface, so a backend that passes
here behaves like the mock wherever the contract reaches.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fakes.graph import FakeGraph
from fakes.servicenow import FakeServiceNow
from fakes.wiring import http_service

from countersign.connectors import (
    ConnectorRejected,
    InboundEmail,
    Mailbox,
    OutboundEmail,
    TicketDraft,
    TicketPriority,
    TicketStatus,
    TicketSystem,
)
from countersign.connectors.graph import GraphMailbox
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.servicenow import STATES, ServiceNowTicketSystem

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


@dataclass
class MailHarness:
    mailbox: Mailbox
    deliver: Callable[[InboundEmail], None]
    sent: Callable[[], list[OutboundEmail]]


@dataclass
class TicketHarness:
    tickets: TicketSystem
    set_status: Callable[[str, TicketStatus], None]
    count: Callable[[], int]


def mock_mail() -> MailHarness:
    box = MockMailbox()
    return MailHarness(box, box.deliver, lambda: list(box.sent))


def mock_tickets() -> TicketHarness:
    system = MockTicketSystem()
    return TicketHarness(system, system.set_status, system.count)


def graph_mail() -> MailHarness:
    fake = FakeGraph()
    box = GraphMailbox(
        http_service("graph", fake),
        tenant_id=fake.tenant_id,
        client_id=fake.client_id,
        client_secret=fake.client_secret,
        mailbox=fake.mailbox,
        page_size=2,  # small, so paging is exercised by the contract too
    )
    return MailHarness(box, fake.deliver, fake.sent)


def servicenow_tickets() -> TicketHarness:
    fake = FakeServiceNow()
    http = http_service(
        "servicenow", fake, base_url=fake.instance, auth=(fake.username, fake.password)
    )
    codes = {status: code for code, status in STATES.items()}
    return TicketHarness(
        ServiceNowTicketSystem(http),
        lambda ticket_id, status: fake.set_state(ticket_id, codes[status]),
        fake.count,
    )


MAIL_BACKENDS: dict[str, Callable[[], MailHarness]] = {"mock": mock_mail, "graph": graph_mail}
TICKET_BACKENDS: dict[str, Callable[[], TicketHarness]] = {
    "mock": mock_tickets,
    "servicenow": servicenow_tickets,
}


@pytest.fixture(params=list(MAIL_BACKENDS))
def mail(request) -> MailHarness:
    return MAIL_BACKENDS[request.param]()


@pytest.fixture(params=list(TICKET_BACKENDS))
def tickets(request) -> TicketHarness:
    return TICKET_BACKENDS[request.param]()


def email(n: int, *, minutes: int = 0) -> InboundEmail:
    return InboundEmail(
        message_id=f"<msg-{n}@mail.example>",
        sender=f"requester{n}@corp.example",
        subject=f"New vendor {n}",
        body=f"Please onboard vendor {n}.\nIt will process personal data.",
        received_at=T0 + timedelta(minutes=minutes),
    )


def draft(key: str = "action-1") -> TicketDraft:
    return TicketDraft(
        idempotency_key=key,
        summary="Vendor risk review: Acme Labs",
        description="Tier HIGH. Questionnaire sent.",
        priority=TicketPriority.HIGH,
    )


# Mailbox ----------------------------------------------------------------------


def test_an_empty_inbox_fetches_nothing(mail):
    """Covers: M5-REQ-01a"""
    batch = mail.mailbox.fetch_since(None)
    assert batch.emails == ()
    assert batch.rejected == ()


def test_messages_come_back_oldest_first_and_intact(mail):
    """Covers: M5-REQ-01a, M5-REQ-01c"""
    late, early = email(2, minutes=5), email(1, minutes=0)
    mail.deliver(late)
    mail.deliver(early)
    assert mail.mailbox.fetch_since(None).emails == (early, late)


def test_since_is_inclusive_and_skips_older_messages(mail):
    """The boundary message comes back: a poll never misses one that
    arrived in the same second as the last one stored.

    Covers: M5-REQ-01a
    """
    for n, minutes in ((1, 0), (2, 5), (3, 10)):
        mail.deliver(email(n, minutes=minutes))
    batch = mail.mailbox.fetch_since(T0 + timedelta(minutes=5))
    assert [m.message_id for m in batch.emails] == ["<msg-2@mail.example>", "<msg-3@mail.example>"]


def test_a_sent_message_reaches_the_outside(mail):
    """Covers: M5-REQ-01a"""
    message = OutboundEmail(
        to=("security@vendor.example",), subject="Questionnaire", body="Q1. ..."
    )
    mail.mailbox.send(message)
    assert mail.sent() == [message]


# Tickets ----------------------------------------------------------------------


def test_a_new_ticket_is_new_and_carries_its_key(tickets):
    """Covers: M5-REQ-01b"""
    ticket = tickets.tickets.create_ticket(draft())
    assert ticket.status is TicketStatus.NEW
    assert ticket.id
    assert ticket.number
    assert ticket.idempotency_key == "action-1"
    assert tickets.tickets.get_ticket(ticket.id) == ticket


def test_status_changes_made_outside_are_read_back(tickets):
    """Covers: M5-REQ-01b, M5-REQ-01c"""
    ticket = tickets.tickets.create_ticket(draft())
    tickets.set_status(ticket.id, TicketStatus.RESOLVED)
    assert tickets.tickets.get_ticket(ticket.id).status is TicketStatus.RESOLVED


def test_the_same_key_opens_one_ticket(tickets):
    """Covers: M5-REQ-03e, ADR-0011"""
    first = tickets.tickets.create_ticket(draft("action-7"))
    again = tickets.tickets.create_ticket(draft("action-7"))
    other = tickets.tickets.create_ticket(draft("action-8"))
    assert again.id == first.id
    assert other.id != first.id
    assert tickets.count() == 2


def test_an_unknown_ticket_is_a_404(tickets):
    """Covers: M5-REQ-01b, M5-REQ-04a"""
    with pytest.raises(ConnectorRejected) as caught:
        tickets.tickets.get_ticket("does-not-exist")
    assert caught.value.status == 404
    assert not caught.value.retryable
    assert caught.value.operation == "get_ticket"
