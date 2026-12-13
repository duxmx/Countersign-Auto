"""What a page shows, worked out from records. Pure functions, no database,
so the wording and the arithmetic are tested without a browser."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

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
from countersign.risk.policy import DATA_POINTS, FLOORS, Assessment, Signal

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
FIELD_LABELS = {
    "vendor_name": "vendor",
    "vendor_website": "website",
    "service_summary": "service",
    "data_categories": "data",
    "system_access": "access",
    "hosting": "hosting",
}
ACCESS_PHRASES = {
    "none": "No access to our systems",
    "read": "Read access to our systems",
    "write": "Write access to our systems",
    "admin": "Admin access to our systems",
}
HOSTING_PHRASES = {
    "vendor_cloud": "Runs in the vendor's cloud",
    "on_premises": "Runs on our premises",
}
# Every signal is drawn on one fixed scale, so a bar's length means the
# same number of points on every screen. The largest single signal is the
# most sensitive data category.
RAMP_MAX = max(DATA_POINTS.values())


def request_ref(request: VendorRequest) -> str:
    """An accession number for a request, as a lab would print it. Built
    from the ID alone, so the audit trail, which has only the ID, prints
    the same number."""
    return f"VR-{request.id:04d}"


def action_ref(action: ProposedAction) -> str:
    return f"A-{action.id:04d}"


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


def signal_label(signal: Signal) -> str:
    """One signal in plain words. Unknowns say what they were scored as,
    because unknown is risky, not safe (ADR-0007)."""
    value = signal.value
    if signal.name == "data":
        if value == "unknown":
            return "Data not stated, scored as confidential"
        return f"{value.capitalize()} data"
    if signal.name == "system_access":
        if value == "unknown":
            return "Access not stated, scored as write"
        return ACCESS_PHRASES.get(value, signal.reason)
    if signal.name == "hosting":
        if value == "unknown":
            return "Hosting not stated, scored as the vendor's cloud"
        return HOSTING_PHRASES.get(value, signal.reason)
    if signal.name == "vendor_identified":
        return "Vendor not named, so it cannot be checked"
    if signal.name == "incomplete_intake":
        fields = [FIELD_LABELS.get(f.strip(), f.strip()) for f in value.split(",")]
        noun = "field" if len(fields) == 1 else "fields"
        return f"{len(fields)} {noun} not stated: {', '.join(fields)}"
    return signal.reason


def signals_of(assessment: Assessment) -> tuple[SignalRow, ...]:
    return tuple(
        SignalRow(
            label=signal_label(s),
            points=s.points,
            ramp=min(100, round(100 * s.points / RAMP_MAX)),
        )
        for s in sorted(assessment.signals, key=lambda s: -s.points)
    )


def floors_of(assessment: Assessment) -> tuple[str, ...]:
    """Each floor that raised the tier, as its rule reads."""
    rules = {rule.name: rule.description for rule in FLOORS}
    return tuple(rules.get(name, name) for name in assessment.floors)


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


@dataclass(frozen=True)
class AuditRow:
    id: int
    when: str
    actor: str
    action: str
    entity: str
    href: str | None
    detail: str


def audit_row(entry: AuditEntry) -> AuditRow:
    """One audit entry as the trail shows it. The detail is every recorded
    key and value, in the order recorded, with nothing left out."""
    label = ENTITY_LABELS.get(entry.entity_type, entry.entity_type)
    if entry.entity_type == "request":
        entity, href = f"{label} VR-{entry.entity_id:04d}", f"/requests/{entry.entity_id}"
    elif entry.entity_type == "action":
        entity, href = f"{label} A-{entry.entity_id:04d}", f"/actions/{entry.entity_id}"
    else:
        entity, href = f"{label} {entry.entity_id}", None
    parts = []
    for key, value in entry.detail.items():
        shown = value if isinstance(value, str) else json.dumps(value)
        parts.append(f"{key}: {shown}")
    return AuditRow(
        id=entry.id,
        when=when(entry.occurred_at),
        actor=entry.actor,
        action=entry.action,
        entity=entity,
        href=href,
        detail="; ".join(parts),
    )
