"""What a page shows, worked out from records. Pure functions, no database,
so the wording and the arithmetic are tested without a browser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from countersign import refs
from countersign.agent.payloads import (
    ActionKind,
    CreateTicketPayload,
    InvalidPayload,
    Payload,
    SendEmailPayload,
    parse_payload,
)
from countersign.db.models import (
    ActionStatus,
    AuditEntry,
    ProposedAction,
    RequestStatus,
    VendorRequest,
)
from countersign.extraction.facts import UNKNOWN, VendorFacts
from countersign.risk.policy import DATA_POINTS, Assessment
from countersign.risk.wording import signal_label

KIND_LABELS = {
    ActionKind.SEND_EMAIL.value: "Questionnaire email",
    ActionKind.CREATE_TICKET.value: "Review ticket",
}
APPROVE_LABELS = {
    ActionKind.SEND_EMAIL.value: "Approve and send",
    ActionKind.CREATE_TICKET.value: "Approve and file",
}
ACTION_STATUS_LABELS = {
    ActionStatus.PENDING: "Pending decision",
    ActionStatus.APPROVED: "Approved, waiting to be carried out",
    ActionStatus.REJECTED: "Rejected",
    ActionStatus.EXECUTING: "Being carried out",
    ActionStatus.EXECUTED: "Done",
    ActionStatus.FAILED: "Failed",
    ActionStatus.UNKNOWN: "Outcome unknown",
}
REQUEST_STATUS_LABELS = {
    RequestStatus.RECEIVED: "Received",
    RequestStatus.IN_REVIEW: "In review",
    RequestStatus.CLOSED: "Closed",
}
# Every signal is drawn on one fixed scale, so a bar's length means the
# same number of points on every screen. The largest single signal is the
# most sensitive data category.
RAMP_MAX = max(DATA_POINTS.values())


def request_ref(request: VendorRequest) -> str:
    return refs.request_ref(request.id)


def action_ref(action: ProposedAction) -> str:
    return refs.action_ref(action.id)


def is_synthetic(sender: str) -> bool:
    """Whether a sender is on a domain reserved for examples (RFC 2606), so
    the request is sample data and can never be a real one (M8-REQ-06c)."""
    domain = sender.rpartition("@")[2].strip().lower().rstrip(".")
    return domain == "example" or domain.endswith(".example")


def _parse(iso: str) -> datetime:
    moment = datetime.fromisoformat(iso)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def when(iso: str | None) -> str:
    """A stored time for people: day, month, year and minute, in UTC, said so."""
    if not iso:
        return ""
    moment = _parse(iso).astimezone(UTC)
    return f"{moment.day} {moment:%b %Y, %H:%M} UTC"


def waited(since: str, now: datetime) -> str:
    """How long something has waited, to the minute, then hours, then days."""
    minutes = max(0, int((now - _parse(since)).total_seconds() // 60))
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {rest} min" if rest else f"{hours} h"
    return f"{hours // 24} days"


@dataclass(frozen=True)
class Fact:
    label: str
    value: str
    missing: bool


def facts_of(facts: VendorFacts) -> tuple[Fact, ...]:
    """The extracted facts in reading order, each marked if not stated."""
    missing = set(facts.missing)

    def fact(label: str, key: str, value: str | None) -> Fact:
        return Fact(label, "Not stated" if key in missing else (value or ""), key in missing)

    data = ", ".join(c.value.capitalize() for c in facts.data_categories)
    return (
        fact("Vendor", "vendor_name", None if facts.vendor_name == UNKNOWN else facts.vendor_name),
        fact("Data", "data_categories", data),
        fact("Access", "system_access", facts.system_access.value.capitalize()),
        fact("Hosting", "hosting", facts.hosting.value.replace("_", " ").capitalize()),
        fact("Website", "vendor_website", facts.vendor_website),
    )


@dataclass(frozen=True)
class SignalRow:
    label: str
    points: int
    ramp: int  # percent of RAMP_MAX, 0 to 100


def signals_of(assessment: Assessment) -> tuple[SignalRow, ...]:
    return tuple(
        SignalRow(
            label=signal_label(s),
            points=s.points,
            ramp=min(100, round(100 * s.points / RAMP_MAX)),
        )
        for s in sorted(assessment.signals, key=lambda s: -s.points)
    )


@dataclass(frozen=True)
class Outgoing:
    """The exact payload as a reviewer should read it, or why it cannot be
    read. A payload that no longer fits its schema would be recorded as
    failed rather than sent (ADR-0012), and the screen says so."""

    email: SendEmailPayload | None = None
    ticket: CreateTicketPayload | None = None
    problem: str | None = None


def outgoing(action: ProposedAction) -> Outgoing:
    try:
        payload: Payload = parse_payload(action.kind, action.payload)
    except InvalidPayload as exc:
        return Outgoing(problem=str(exc))
    if isinstance(payload, SendEmailPayload):
        return Outgoing(email=payload)
    return Outgoing(ticket=payload)


def headline(action: ProposedAction, vendor: str | None) -> str:
    """The decision screen's title: what would happen, and to whom."""
    what = {
        ActionKind.SEND_EMAIL.value: "Send questionnaire email",
        ActionKind.CREATE_TICKET.value: "File review ticket",
    }.get(action.kind, action.kind)
    return f"{what}: {vendor}" if vendor else what


def vendor_of(facts: VendorFacts | None) -> str | None:
    if facts is None or facts.vendor_name == UNKNOWN:
        return None
    return facts.vendor_name


# Records the audit log can name, and where the dashboard shows each.
ENTITY_TYPES = ("request", "action", "principal", "api_key", "web_session")
ENTITY_LABELS = {
    "request": "Request",
    "action": "Proposal",
    "principal": "Principal",
    "api_key": "API key",
    "web_session": "Session",
}


# Audit detail values that came from outside the company: a message ID is
# a header the sender chose, and a rejected vendor name is what a model
# read from the email before the grounding check refused it (ADR-0008).
OUTSIDE_DETAIL_KEYS = frozenset({"source_message_id", "rejected_vendor_name"})


@dataclass(frozen=True)
class DetailPart:
    key: str
    value: str
    outside: bool


@dataclass(frozen=True)
class AuditRow:
    id: int
    when: str
    actor: str
    action: str
    entity_type: str
    entity_label: str
    entity_ref: str
    href: str | None
    detail: tuple[DetailPart, ...]

    @property
    def detail_text(self) -> str:
        return "; ".join(f"{part.key}: {part.value}" for part in self.detail)


def audit_row(entry: AuditEntry) -> AuditRow:
    """One audit entry as the trail shows it. The detail is every recorded
    key and value, in the order recorded, with nothing left out."""
    label = ENTITY_LABELS.get(entry.entity_type, entry.entity_type)
    if entry.entity_type == "request":
        ref, href = refs.request_ref(entry.entity_id), f"/requests/{entry.entity_id}"
    elif entry.entity_type == "action":
        ref, href = refs.action_ref(entry.entity_id), f"/actions/{entry.entity_id}"
    else:
        ref, href = str(entry.entity_id), None
    detail = tuple(
        DetailPart(
            key=key,
            value=value if isinstance(value, str) else json.dumps(value),
            outside=key in OUTSIDE_DETAIL_KEYS and value is not None,
        )
        for key, value in entry.detail.items()
    )
    return AuditRow(
        id=entry.id,
        when=when(entry.occurred_at),
        actor=entry.actor,
        action=entry.action,
        entity_type=entry.entity_type,
        entity_label=label,
        entity_ref=ref,
        href=href,
        detail=detail,
    )


REF_PATTERN = re.compile(r"^(VR|A)-0*(\d{1,9})$")
NUMBER_PATTERN = re.compile(r"^\d{1,9}$")
PREFIX_TYPES = {"VR": "request", "A": "action"}


class FilterProblem(ValueError):
    """The audit filter cannot be read as one record."""


def parse_record(entity_type: str | None, number: str | None) -> tuple[str, int] | None:
    """The record an audit filter names, or None for the whole log.

    Takes a reference as printed (``VR-0012``, ``A-0024``), which names its
    own kind, or a kind and a bare number. Raises FilterProblem otherwise.
    """
    entity_type = entity_type or None
    text = (number or "").strip().upper()
    if entity_type is not None and entity_type not in ENTITY_TYPES:
        raise FilterProblem("That kind of record does not exist.")
    if not text:
        if entity_type is None:
            return None
        raise FilterProblem("Give the record's number or reference as well.")
    if found := REF_PATTERN.match(text):
        named = PREFIX_TYPES[found.group(1)]
        if entity_type not in (None, named):
            raise FilterProblem(
                f"{text} is a {ENTITY_LABELS[named].lower()}, not a "
                f"{ENTITY_LABELS[entity_type].lower()}."
            )
        return named, int(found.group(2))
    if NUMBER_PATTERN.match(text):
        if entity_type is None:
            raise FilterProblem("Choose the kind of record, or give a reference such as VR-0012.")
        return entity_type, int(text)
    raise FilterProblem("Give a number, or a reference such as VR-0012 or A-0024.")
