"""Tickets in ServiceNow, through its Table API (M5-REQ-06a).

**Run once against a live instance; tested against an emulator.** The tests
run this code against ``tests/fakes/servicenow.py``, an in-memory emulator
written from ServiceNow's public Table API documentation. It was also run
once, by hand, against a developer instance on the Brazil release with
``scripts/servicenow_live_check.py`` (``docs/servicenow-live-run.md``):
create, the key lookup and reading state held. The failure paths (retries,
an unknown outcome and the lookup after it) have run only against the
emulator.

Known gap: the caller is not set, and ServiceNow's incident form needs one
before a person can resolve the ticket.

Calls used:

* ``POST /api/now/table/{table}`` to create, with ``correlation_id`` set to
  the draft's idempotency key.
* ``GET /api/now/table/{table}?sysparm_query=correlation_id=<key>`` to find a
  ticket by that key.
* ``GET /api/now/table/{table}/{sys_id}`` to read one.

The table defaults to ``incident`` because every instance has it; a team
with a vendor-risk or request table sets ``COUNTERSIGN_SERVICENOW_TABLE``.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from countersign.connectors.errors import OutcomeUnknown
from countersign.connectors.http import HttpService
from countersign.connectors.models import Ticket, TicketDraft, TicketPriority, TicketStatus

log = logging.getLogger(__name__)

SERVICE = "servicenow"

# Incident ``state`` values as the Table API returns them (not display values).
STATES: dict[str, TicketStatus] = {
    "1": TicketStatus.NEW,
    "2": TicketStatus.IN_PROGRESS,
    "3": TicketStatus.ON_HOLD,
    "6": TicketStatus.RESOLVED,
    "7": TicketStatus.CLOSED,
    "8": TicketStatus.CANCELLED,
}

# ServiceNow derives priority from urgency and impact (1 high, 3 low).
LEVELS: dict[TicketPriority, str] = {
    TicketPriority.HIGH: "1",
    TicketPriority.MEDIUM: "2",
    TicketPriority.LOW: "3",
}

FIELDS = "sys_id,number,state,correlation_id"
# Raw values, and references as bare sys_ids rather than links.
READ_PARAMS = {"sysparm_fields": FIELDS, "sysparm_exclude_reference_link": "true"}


class _Record(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sys_id: str = Field(min_length=1)
    number: str
    state: str
    correlation_id: str = ""


class _One(BaseModel):
    result: _Record


class _Many(BaseModel):
    result: list[_Record]


class ServiceNowTicketSystem:
    service = SERVICE

    def __init__(self, http: HttpService, *, table: str = "incident") -> None:
        self._http = http
        self._path = f"/api/now/table/{quote(table, safe='')}"

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        """Return the ticket already filed under the draft's key, or file one.

        After an unknown outcome the ticket may exist, so look again before
        filing; file a second time only if it does not (ADR-0011). Two
        unknown outcomes in a row go back to the caller as ``OutcomeUnknown``.
        """
        existing = self._find(draft.idempotency_key)
        if existing is not None:
            return existing
        try:
            return self._create(draft)
        except OutcomeUnknown:
            found = self._find(draft.idempotency_key)
            if found is not None:
                log.info(
                    "ticket found after an unknown outcome",
                    extra={"service": SERVICE, "ticket": found.number},
                )
                return found
            log.warning(
                "ticket not found after an unknown outcome; filing again",
                extra={"service": SERVICE},
            )
            return self._create(draft)

    def get_ticket(self, ticket_id: str) -> Ticket:
        # Quoted, so an id like "../x" stays one path segment.
        response = self._http.call(
            "get_ticket",
            "GET",
            f"{self._path}/{quote(ticket_id, safe='')}",
            changes_state=False,
            params=READ_PARAMS,
        )
        record = self._http.parse(_One, self._http.json(response, "get_ticket"), "get_ticket")
        return _ticket(record.result)

    def _create(self, draft: TicketDraft) -> Ticket:
        level = LEVELS[draft.priority]
        response = self._http.call(
            "create_ticket",
            "POST",
            self._path,
            changes_state=True,
            params=READ_PARAMS,
            json={
                "short_description": draft.summary,
                "description": draft.description,
                "urgency": level,
                "impact": level,
                "correlation_id": draft.idempotency_key,
                "correlation_display": "countersign",
            },
        )
        body = self._http.json(response, "create_ticket")
        return _ticket(self._http.parse(_One, body, "create_ticket").result)

    def _find(self, key: str) -> Ticket | None:
        # The key's characters are limited by TicketDraft, so it cannot add
        # a condition to this query.
        response = self._http.call(
            "find_ticket",
            "GET",
            self._path,
            changes_state=False,
            params={
                **READ_PARAMS,
                "sysparm_query": f"correlation_id={key}^ORDERBYsys_created_on",
                "sysparm_limit": "1",
            },
        )
        found = self._http.parse(_Many, self._http.json(response, "find_ticket"), "find_ticket")
        return _ticket(found.result[0]) if found.result else None


def _ticket(record: _Record) -> Ticket:
    return Ticket(
        id=record.sys_id,
        number=record.number,
        status=STATES.get(record.state, TicketStatus.UNKNOWN),
        idempotency_key=record.correlation_id or None,
    )
