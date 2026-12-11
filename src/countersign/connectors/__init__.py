"""Connectors to the mail and ticketing systems vendor onboarding runs on.

Each kind of system has an interface (``base``), an in-memory mock used
whenever credentials are absent (``mock``, ADR-0006), and a live connector
over the service's REST API. Live calls go through ``http.HttpService``,
which applies the retry rule of ADR-0011.
"""

from countersign.connectors.base import Mailbox, TicketSystem
from countersign.connectors.errors import (
    ConnectorError,
    ConnectorRejected,
    ConnectorUnavailable,
    OutcomeUnknown,
    UnexpectedResponse,
)
from countersign.connectors.models import (
    InboundEmail,
    MailBatch,
    OutboundEmail,
    RejectedMessage,
    Ticket,
    TicketDraft,
    TicketPriority,
    TicketStatus,
)

__all__ = [
    "ConnectorError",
    "ConnectorRejected",
    "ConnectorUnavailable",
    "InboundEmail",
    "MailBatch",
    "Mailbox",
    "OutboundEmail",
    "OutcomeUnknown",
    "RejectedMessage",
    "Ticket",
    "TicketDraft",
    "TicketPriority",
    "TicketStatus",
    "TicketSystem",
    "UnexpectedResponse",
]
