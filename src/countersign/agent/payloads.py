"""What each kind of action carries, validated (M6-REQ-02a).

A payload is checked against its schema when it is proposed and again just
before it is executed. The second check matters even though the database
fixes the payload (ADR-0012): a schema can tighten between proposal and
execution, and a stored payload that no longer fits is recorded as failed,
never sent half-understood.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from countersign.connectors.models import OutboundEmail, TicketDraft, TicketPriority


class ActionKind(StrEnum):
    SEND_EMAIL = "send_email"
    CREATE_TICKET = "create_ticket"


class InvalidPayload(ValueError):
    """The payload does not fit its kind's schema, or the kind is unknown."""


class _Payload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SendEmailPayload(_Payload):
    to: tuple[str, ...] = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)

    def to_outbound(self) -> OutboundEmail:
        return OutboundEmail(to=self.to, subject=self.subject, body=self.body)


class CreateTicketPayload(_Payload):
    summary: str = Field(min_length=1, max_length=160)
    description: str
    priority: TicketPriority
    # Optional, so a proposal stored before it existed still parses.
    requester: str | None = Field(default=None, max_length=254)

    def to_draft(self, idempotency_key: str) -> TicketDraft:
        """The ticket to file. The key comes from the action
        (``db.ticket_key``), so a retry of the same action finds the ticket it
        already filed (ADR-0011)."""
        return TicketDraft(
            idempotency_key=idempotency_key,
            summary=self.summary,
            description=self.description,
            priority=self.priority,
            requester_email=self.requester,
        )


Payload = SendEmailPayload | CreateTicketPayload

SCHEMAS: dict[ActionKind, type[_Payload]] = {
    ActionKind.SEND_EMAIL: SendEmailPayload,
    ActionKind.CREATE_TICKET: CreateTicketPayload,
}


def parse_payload(kind: str, payload: dict[str, Any]) -> Payload:
    """``payload`` validated for ``kind``, or ``InvalidPayload`` saying why."""
    try:
        schema = SCHEMAS[ActionKind(kind)]
    except ValueError:
        raise InvalidPayload(f"unknown action kind: {kind!r}") from None
    try:
        parsed = schema.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "payload"
        raise InvalidPayload(f"{kind} payload, {where}: {first['msg']}") from exc
    if isinstance(parsed, SendEmailPayload):
        # The connector's own rules on addresses apply at proposal time too.
        try:
            parsed.to_outbound()
        except ValidationError as exc:
            raise InvalidPayload(f"{kind} payload: {exc.errors()[0]['msg']}") from exc
    return cast(Payload, parsed)
