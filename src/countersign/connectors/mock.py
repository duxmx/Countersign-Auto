"""In-memory connectors, used whenever a service has no credentials (ADR-0006).

They keep the same contract as the live connectors, including deduplication
by idempotency key and a 404 for an unknown ticket, so a demo or a test run
on them exercises the same paths the live ones would.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from datetime import datetime

from countersign.connectors.errors import ConnectorRejected
from countersign.connectors.models import (
    InboundEmail,
    MailBatch,
    OutboundEmail,
    RejectedMessage,
    Ticket,
    TicketDraft,
    TicketStatus,
)


class MockMailbox:
    service = "mock-mail"

    def __init__(self, messages: Iterable[InboundEmail | RejectedMessage] = ()) -> None:
        self._inbox: list[InboundEmail] = []
        self._rejected: list[RejectedMessage] = []
        self.sent: list[OutboundEmail] = []
        for message in messages:
            self.deliver(message)

    def deliver(self, message: InboundEmail | RejectedMessage) -> None:
        """Put a message in the inbox, as a sender would."""
        if isinstance(message, RejectedMessage):
            self._rejected.append(message)
        else:
            self._inbox.append(message)

    def fetch_since(self, since: datetime | None) -> MailBatch:
        emails = sorted(
            (m for m in self._inbox if since is None or m.received_at >= since),
            key=lambda m: m.received_at,
        )
        return MailBatch(emails=tuple(emails), rejected=tuple(self._rejected))

    def send(self, email: OutboundEmail) -> None:
        self.sent.append(email)


class MockTicketSystem:
    service = "mock-tickets"

    def __init__(self) -> None:
        self._tickets: dict[str, Ticket] = {}
        self._numbers = itertools.count(1001)

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        for ticket in self._tickets.values():
            if ticket.idempotency_key == draft.idempotency_key:
                return ticket
        n = next(self._numbers)
        ticket = Ticket(
            id=f"mock-{n}",
            number=f"MOCK{n:07d}",
            status=TicketStatus.NEW,
            idempotency_key=draft.idempotency_key,
        )
        self._tickets[ticket.id] = ticket
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket:
        try:
            return self._tickets[ticket_id]
        except KeyError:
            raise ConnectorRejected(
                self.service, "get_ticket", "no such ticket", status=404
            ) from None

    def set_status(self, ticket_id: str, status: TicketStatus) -> None:
        """Move a ticket on, as someone working it in the real tool would."""
        self._tickets[ticket_id] = self.get_ticket(ticket_id).model_copy(update={"status": status})

    def count(self) -> int:
        return len(self._tickets)
