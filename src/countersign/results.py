"""What the MCP server's tools and the REST API return: typed, so a client
sees a schema, and flat enough for a model to read.

One set of shapes for both surfaces (M9-REQ-02d), so a request reads the
same whichever one returns it.

Fields named ``untrusted_*`` hold text written outside the company, as it
arrived (M7-REQ-04a). Vendor facts are extracted from that text, so they
are no more trustworthy; the MCP server's instructions and ``docs/api.md``
say so.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from countersign.db.audit import OUTSIDE_DETAIL_KEYS
from countersign.db.models import AuditEntry, ProposedAction, VendorRequest
from countersign.db.monitor import Monitor
from countersign.extraction.facts import VendorFacts
from countersign.operations import RequestDetail
from countersign.risk.store import AssessmentRecord


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True)


class RequestSummary(_Result):
    id: int
    status: str
    version: int
    sender: str
    received_at: str
    untrusted_subject: str

    @classmethod
    def of(cls, request: VendorRequest) -> RequestSummary:
        return cls(
            id=request.id,
            status=request.status.value,
            version=request.version,
            sender=request.sender,
            received_at=request.received_at,
            untrusted_subject=request.subject,
        )


class ActionSummary(_Result):
    id: int
    request_id: int
    kind: str
    status: str
    version: int
    proposed_by: str
    decided_by: str | None

    @classmethod
    def of(cls, action: ProposedAction) -> ActionSummary:
        return cls(**_summary_fields(action))


class ActionView(ActionSummary):
    """One action in full: the exact payload a reviewer approves or rejects."""

    payload: dict[str, Any]
    decision_note: str | None
    executed_at: str | None
    result: dict[str, Any]
    outcome_detail: str | None

    @classmethod
    def of(cls, action: ProposedAction) -> ActionView:
        return cls(
            **_summary_fields(action),
            payload=action.payload,
            decision_note=action.decision_note,
            executed_at=action.executed_at,
            result=action.result,
            outcome_detail=action.outcome_detail,
        )


def _summary_fields(action: ProposedAction) -> dict[str, Any]:
    return {
        "id": action.id,
        "request_id": action.request_id,
        "kind": action.kind,
        "status": action.status.value,
        "version": action.version,
        "proposed_by": action.proposed_by,
        "decided_by": action.decided_by,
    }


class AssessmentView(_Result):
    tier: str
    score: int
    reasons: list[str]
    floors: list[str]
    policy_version: str

    @classmethod
    def of(cls, record: AssessmentRecord) -> AssessmentView:
        a = record.assessment
        return cls(
            tier=a.tier.value,
            score=a.score,
            reasons=[f"{s.reason} (+{s.points})" for s in a.signals],
            floors=list(a.floors),
            policy_version=a.policy_version,
        )


class RequestView(RequestSummary):
    """One request with what is known about it."""

    untrusted_body: str
    facts: VendorFacts | None
    assessment: AssessmentView | None
    actions: list[ActionSummary]

    @classmethod
    def of(cls, detail: RequestDetail) -> RequestView:  # type: ignore[override]
        return cls(
            **RequestSummary.of(detail.request).model_dump(),
            untrusted_body=detail.request.body,
            facts=detail.extraction.facts if detail.extraction else None,
            assessment=AssessmentView.of(detail.assessment) if detail.assessment else None,
            actions=[ActionSummary.of(a) for a in detail.actions],
        )


class InboxCheck(_Result):
    new_request_ids: list[int]
    already_stored: int
    unreadable: list[str]


class TicketState(_Result):
    request_id: int
    action_id: int
    ticket_number: str
    status: str
    request_closed: bool
    # Open proposals keeping a finished ticket's request open (ADR-0019).
    waiting_on: list[int]


class TrackingView(_Result):
    tickets: list[TicketState]
    skipped: list[str]


class RequestList(_Result):
    requests: list[RequestSummary]


class ActionList(_Result):
    actions: list[ActionSummary]


class MonitorView(_Result):
    """The dashboard's counts (M8-REQ-04a, M9-REQ-02c)."""

    requests_by_status: dict[str, int]
    open_requests_by_tier: dict[str, int]
    pending_actions: int
    oldest_pending_at: str | None

    @classmethod
    def of(cls, counts: Monitor) -> MonitorView:
        return cls(
            requests_by_status=counts.by_status,
            open_requests_by_tier=counts.open_by_tier,
            pending_actions=counts.pending_actions,
            oldest_pending_at=counts.oldest_pending_at,
        )


class Health(_Result):
    status: str


class AuditEntryView(_Result):
    """One audit entry. ``untrusted_detail_keys`` names the keys of ``detail``
    whose values were written outside the company."""

    id: int
    occurred_at: str
    actor: str
    action: str
    entity_type: str
    entity_id: int
    detail: dict[str, Any]
    untrusted_detail_keys: list[str]

    @classmethod
    def of(cls, entry: AuditEntry) -> AuditEntryView:
        return cls(
            id=entry.id,
            occurred_at=entry.occurred_at,
            actor=entry.actor,
            action=entry.action,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            detail=entry.detail,
            untrusted_detail_keys=sorted(OUTSIDE_DETAIL_KEYS & entry.detail.keys()),
        )


class AuditPage(_Result):
    """Entries newest first. ``next`` is the URL of the following page, or
    null on the last."""

    entries: list[AuditEntryView]
    next: str | None
