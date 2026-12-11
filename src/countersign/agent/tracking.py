"""Following each filed ticket until its request can close (M6-REQ-06).

A request is closed when the security team finishes its ticket in the
ticketing system: resolved, closed or cancelled. A ticket still open writes
nothing, so tracking every run costs reads, not history.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field

from countersign.connectors.base import TicketSystem
from countersign.connectors.errors import ConnectorError
from countersign.connectors.models import TicketStatus
from countersign.db.actions import executed_tickets_on_open_requests
from countersign.db.errors import DataError
from countersign.db.models import RequestStatus
from countersign.db.requests import get_request, set_request_status

log = logging.getLogger(__name__)

FINISHED = frozenset({TicketStatus.RESOLVED, TicketStatus.CLOSED, TicketStatus.CANCELLED})


@dataclass(frozen=True)
class TrackedTicket:
    request_id: int
    action_id: int
    ticket_number: str
    status: TicketStatus
    request_closed: bool


@dataclass(frozen=True)
class TrackReport:
    tickets: tuple[TrackedTicket, ...] = ()
    # (action id, why it could not be checked)
    skipped: tuple[tuple[int, str], ...] = field(default=())


def track_tickets(conn: sqlite3.Connection, tickets: TicketSystem, *, actor: str) -> TrackReport:
    """Check every filed ticket on an open request; close the requests whose
    ticket is finished. One ticket's failure does not stop the others."""
    seen: list[TrackedTicket] = []
    skipped: list[tuple[int, str]] = []
    for action in executed_tickets_on_open_requests(conn):
        ticket_id = action.result.get("ticket_id")
        service = action.result.get("service")
        if not ticket_id:
            skipped.append((action.id, "no ticket id recorded"))
            continue
        if service != tickets.service:
            # Filed in another system, such as the mock before going live.
            skipped.append((action.id, f"filed in {service}, not {tickets.service}"))
            continue
        try:
            ticket = tickets.get_ticket(ticket_id)
        except ConnectorError as exc:
            skipped.append((action.id, str(exc)))
            continue
        closed = False
        if ticket.status in FINISHED:
            request = get_request(conn, action.request_id)
            try:
                set_request_status(
                    conn,
                    action.request_id,
                    expected_version=request.version,
                    status=RequestStatus.CLOSED,
                    actor=actor,
                    reason={"ticket": ticket.number, "ticket_status": ticket.status.value},
                )
                closed = True
            except DataError as exc:
                skipped.append((action.id, str(exc)))
        seen.append(
            TrackedTicket(
                request_id=action.request_id,
                action_id=action.id,
                ticket_number=ticket.number,
                status=ticket.status,
                request_closed=closed,
            )
        )
    log.info(
        "tickets tracked",
        extra={
            "checked": len(seen),
            "closed": sum(t.request_closed for t in seen),
            "skipped": len(skipped),
        },
    )
    return TrackReport(tickets=tuple(seen), skipped=tuple(skipped))
