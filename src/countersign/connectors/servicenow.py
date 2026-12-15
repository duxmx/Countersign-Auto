"""Tickets in ServiceNow, through its Table API (M5-REQ-06a).

**Run once against a live instance; tested against an emulator.** The tests
run this code against ``tests/fakes/servicenow.py``, an in-memory emulator
written from ServiceNow's public Table API documentation. It was also run
once, by hand, against a developer instance on the Brazil release with
``scripts/servicenow_live_check.py`` (``docs/servicenow-live-run.md``):
create, the key lookup and reading state held. The failure paths (retries,
an unknown outcome and the lookup after it) have run only against the
emulator.

Calls used:

* ``GET /api/now/table/sys_user`` to find the incident's caller: the active
  user with the requester's email if there is exactly one, otherwise the
  integration user itself. The live run found that ServiceNow's incident
  form will not resolve an incident without a caller, so one filed without
  could not be finished by hand until a person set it. A second live run
  filed incidents with the integration user as caller; matching a requester
  who is a ServiceNow user is tested against the emulator only. Incident
  table only.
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
import re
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

# ServiceNow derives priority from urgency and impact (1 high, 3 low), as
# (urgency, impact). High is not 1/1: on the live run that made a vendor
# review Priority 1 - Critical with a one-hour SLA, the priority of an
# outage. Teams with their own scale set COUNTERSIGN_SERVICENOW_PRIORITIES.
Level = tuple[str, str]
LEVELS: dict[TicketPriority, Level] = {
    TicketPriority.HIGH: ("2", "2"),
    TicketPriority.MEDIUM: ("3", "2"),
    TicketPriority.LOW: ("3", "3"),
}
_LEVEL = re.compile(r"\s*(high|medium|low)\s*=\s*([123])\s*/\s*([123])\s*")


def parse_levels(text: str) -> dict[TicketPriority, Level]:
    """``LEVELS`` with the overrides in ``text``, such as
    ``high=1/2,low=3/3`` (urgency/impact). ``ValueError`` names a part that
    does not fit."""
    levels = dict(LEVELS)
    for part in filter(str.strip, text.split(",")):
        match = _LEVEL.fullmatch(part.lower())
        if match is None:
            raise ValueError(
                f"{part.strip()!r} is not priority=urgency/impact, such as high=2/2;"
                " priorities are high, medium and low, and each level 1 to 3"
            )
        levels[TicketPriority(match[1])] = (match[2], match[3])
    return levels


FIELDS = "sys_id,number,state,correlation_id"
USERS_PATH = "/api/now/table/sys_user"
# Only values that cannot add a condition to an encoded query (``^`` starts
# one, ``=`` and spaces change one) are searched for; anything else is not
# looked up, and the integration user stands in.
SEARCHABLE_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+")
SEARCHABLE_NAME = re.compile(r"[A-Za-z0-9._@-]+")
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


class _User(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sys_id: str = Field(min_length=1)


class _Users(BaseModel):
    result: list[_User]


class ServiceNowTicketSystem:
    service = SERVICE

    def __init__(
        self,
        http: HttpService,
        *,
        table: str = "incident",
        username: str | None = None,
        levels: dict[TicketPriority, Level] | None = None,
    ) -> None:
        self._http = http
        self._levels = levels or LEVELS
        self._path = f"/api/now/table/{quote(table, safe='')}"
        # ``caller_id`` is an incident field; another table may not have it.
        self._sets_caller = table == "incident"
        self._username = username
        self._own_id: str | None = None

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
        urgency, impact = self._levels[draft.priority]
        fields = {
            "short_description": draft.summary,
            "description": draft.description,
            "urgency": urgency,
            "impact": impact,
            "correlation_id": draft.idempotency_key,
            "correlation_display": "countersign",
        }
        caller = self._caller(draft.requester_email) if self._sets_caller else None
        if caller is not None:
            fields["caller_id"] = caller
        response = self._http.call(
            "create_ticket",
            "POST",
            self._path,
            changes_state=True,
            params=READ_PARAMS,
            json=fields,
        )
        body = self._http.json(response, "create_ticket")
        return _ticket(self._http.parse(_One, body, "create_ticket").result)

    def _caller(self, email: str | None) -> str | None:
        """The sys_id to file as caller: the requester when exactly one active
        user has their address, else the integration user, else none."""
        if email and SEARCHABLE_EMAIL.fullmatch(email):
            found = self._users(f"email={email}^active=true")
            if len(found) == 1:
                return found[0]
        if self._own_id is None and self._username:
            if SEARCHABLE_NAME.fullmatch(self._username):
                found = self._users(f"user_name={self._username}")
                self._own_id = found[0] if len(found) == 1 else ""
            else:
                self._own_id = ""
        return self._own_id or None

    def _users(self, query: str) -> list[str]:
        # Two at most: enough to tell one match from several.
        response = self._http.call(
            "find_caller",
            "GET",
            USERS_PATH,
            changes_state=False,
            params={"sysparm_query": query, "sysparm_fields": "sys_id", "sysparm_limit": "2"},
        )
        found = self._http.parse(_Users, self._http.json(response, "find_caller"), "find_caller")
        return [user.sys_id for user in found.result]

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
