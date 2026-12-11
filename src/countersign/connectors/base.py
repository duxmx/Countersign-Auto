"""The two kinds of system Countersign talks to (M5-REQ-01).

Mock and live implementations satisfy these and run the same contract tests
(``tests/test_connector_contract.py``), so code written against the mock
behaves the same against the real thing, as far as the contract reaches.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from countersign.connectors.models import MailBatch, OutboundEmail, Ticket, TicketDraft


class Mailbox(Protocol):
    service: str

    def fetch_since(self, since: datetime | None) -> MailBatch:
        """Messages received at or after ``since`` (all of them for None),
        oldest first. Inclusive, so a message at the boundary is never missed;
        ingestion is idempotent, so seeing it twice costs nothing."""
        ...

    def send(self, email: OutboundEmail) -> None:
        """Send one message. Raises ``OutcomeUnknown`` when it cannot tell
        whether the message went (ADR-0011)."""
        ...


class TicketSystem(Protocol):
    service: str

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        """Open a ticket, or return the one already opened under the same
        idempotency key."""
        ...

    def get_ticket(self, ticket_id: str) -> Ticket:
        """The ticket's current state. Raises ``ConnectorRejected`` with
        status 404 when there is no such ticket."""
        ...
