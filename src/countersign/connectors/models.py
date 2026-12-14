"""What crosses the connector boundary, validated (M5-REQ-01c).

Each live connector turns its service's JSON into these models and back, so
nothing past this point knows which mail or ticketing system is behind it.
A service's own status codes stop at the connector: everything else sees
``TicketStatus``.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class InboundEmail(_Model):
    """A message read from a mailbox.

    ``message_id`` is the RFC 5322 Message-ID, which stays the same however
    often the message is delivered or moved; it is the idempotency key for
    ingestion (ADR-0002).
    """

    message_id: str = Field(min_length=1)
    sender: str = Field(min_length=3, pattern=r"@")
    subject: str
    body: str
    received_at: AwareDatetime


class RejectedMessage(_Model):
    """A message the connector could not turn into an ``InboundEmail``.

    Reported rather than dropped, so a person can see it (M5-REQ-07c).
    """

    source_id: str
    reason: str


class MailBatch(_Model):
    """One fetch: the usable messages, oldest first, and the ones that were not."""

    emails: tuple[InboundEmail, ...] = ()
    rejected: tuple[RejectedMessage, ...] = ()


class OutboundEmail(_Model):
    to: tuple[str, ...] = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str

    @field_validator("to")
    @classmethod
    def _addresses(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for address in value:
            if "@" not in address or any(c.isspace() for c in address):
                raise ValueError(f"not an email address: {address!r}")
        return value


class TicketPriority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TicketStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    ON_HOLD = "on_hold"
    RESOLVED = "resolved"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    # A state this code does not know. Surfaced as such, never guessed.
    UNKNOWN = "unknown"


class TicketDraft(_Model):
    """A ticket to open.

    ``idempotency_key`` identifies the action that asked for it, so opening
    the same ticket twice returns the first one (M5-REQ-03e). 100 characters
    is the length of ServiceNow's ``correlation_id`` field. The characters
    are limited because the key is searched for: in a ServiceNow encoded
    query, ``^`` would start a new condition.
    """

    idempotency_key: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")
    summary: str = Field(min_length=1, max_length=160)
    description: str
    priority: TicketPriority = TicketPriority.MEDIUM
    requester_email: str | None = Field(default=None, max_length=254)
    """Who asked, for a ticket system that records a caller. A hint, not a
    promise: the system may not know the address."""


class Ticket(_Model):
    id: str = Field(min_length=1)
    number: str
    status: TicketStatus
    idempotency_key: str | None = None
