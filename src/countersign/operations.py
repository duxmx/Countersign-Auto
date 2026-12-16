"""The authorized way in: one guarded function per use case (M2-REQ-04).

Every public function here is decorated with ``@requires(<permission>)``.
The decorator checks the permission table before the body runs, and the
body records the authenticated principal's name as the actor, so a caller
can neither skip the check nor claim to be someone else. A test fails if a
public function here declares no permission.

The guard trusts the database, not the ``Principal`` object it is handed:
it re-reads the principal's role and active flag by id, so a hand-built
object claiming ``admin`` gets its real role, and a principal deactivated
after authenticating is refused on its next call.

Dashboard (M8), MCP server (M7) and REST API (M9) call these, never the
data layer directly.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from countersign.agent.drafts import draft_email, draft_ticket
from countersign.agent.executor import execute_action
from countersign.agent.payloads import ActionKind, parse_payload
from countersign.agent.tracking import TrackReport, track_tickets
from countersign.auth import identities as _identities
from countersign.auth import principals as _principals
from countersign.auth.permissions import Permission, PermissionDenied, Role, require
from countersign.connectors import Mailbox, RejectedMessage, TicketSystem
from countersign.connectors.registry import Connectors
from countersign.db import actions as _actions
from countersign.db import audit as _audit
from countersign.db import requests as _requests
from countersign.db.connection import transaction as _transaction
from countersign.db.errors import CloseRefused, ConflictError, NotFoundError
from countersign.db.models import (
    ActionStatus,
    ApiKey,
    AuditEntry,
    IngestResult,
    IssuedKey,
    Principal,
    ProposedAction,
    RequestStatus,
    VendorRequest,
)
from countersign.db.monitor import Monitor, monitor
from countersign.extraction.email import EmailText
from countersign.extraction.facts import Extraction
from countersign.extraction.pipeline import Extractor, extract_email
from countersign.extraction.store import get_extraction, latest_extraction, record_extraction
from countersign.refs import action_ref, request_ref
from countersign.risk.store import (
    AssessmentRecord,
    NotAssessedError,
    assess_request,
    latest_assessment,
)

R = TypeVar("R")

log = logging.getLogger(__name__)


def requires(permission: Permission) -> Callable[[Callable[..., R]], Callable[..., R]]:
    """Guard an operation with ``permission``; the first two arguments of the
    operation must be the connection and the acting principal."""

    def decorate(fn: Callable[..., R]) -> Callable[..., R]:
        @functools.wraps(fn)
        def guarded(conn: sqlite3.Connection, principal: Principal, *args: Any, **kwargs: Any) -> R:
            try:
                current = _principals.get_principal(conn, principal.id)
            except NotFoundError:
                raise PermissionDenied(principal.name, permission) from None
            if current.name != principal.name:
                raise PermissionDenied(principal.name, permission)
            require(current, permission)
            return fn(conn, current, *args, **kwargs)

        guarded.required_permission = permission  # type: ignore[attr-defined]
        return guarded

    return decorate


# Requests and actions ---------------------------------------------------------


@requires(Permission.REQUEST_INGEST)
def ingest(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    source_message_id: str,
    sender: str,
    subject: str,
    body: str,
    received_at: str,
) -> IngestResult:
    return _requests.ingest_request(
        conn,
        source_message_id=source_message_id,
        sender=sender,
        subject=subject,
        body=body,
        received_at=received_at,
        actor=principal.name,
    )


@dataclass(frozen=True)
class PollResult:
    """What one poll of the inbox did: the requests it created, how many
    messages were already stored, and the ones it could not read."""

    new: tuple[int, ...]
    repeats: int
    rejected: tuple[RejectedMessage, ...]


@requires(Permission.REQUEST_INGEST)
def poll_inbox(conn: sqlite3.Connection, principal: Principal, *, mailbox: Mailbox) -> PollResult:
    """Ingest every message received since the newest one stored (M5-REQ-07).

    The fetch starts at the newest stored time, inclusive, so the boundary
    message comes back; ingestion is idempotent on the message ID
    (ADR-0002), so seeing it again creates nothing. At-least-once delivery
    from the mailbox plus idempotent storage gives each message exactly one
    request.

    The fetch happens before any transaction opens, so a slow mail server
    never holds the database's write lock. A connector error propagates and
    nothing is written. A message the connector could not read is logged at
    error level and returned, never dropped silently.
    """
    batch = mailbox.fetch_since(_requests.latest_received_at(conn))
    new: list[int] = []
    repeats = 0
    for email in batch.emails:
        result = _requests.ingest_request(
            conn,
            source_message_id=email.message_id,
            sender=email.sender,
            subject=email.subject,
            body=email.body,
            # UTC, so stored times sort in time order for the next poll.
            received_at=email.received_at.astimezone(UTC).isoformat(),
            actor=principal.name,
        )
        if result.created:
            new.append(result.request.id)
        else:
            repeats += 1
    for message in batch.rejected:
        log.error(
            "mail message rejected",
            extra={
                "service": mailbox.service,
                "source_id": message.source_id,
                "reason": message.reason,
            },
        )
    log.info(
        "inbox polled",
        extra={
            "service": mailbox.service,
            "new": len(new),
            "repeats": repeats,
            "rejected": len(batch.rejected),
        },
    )
    return PollResult(new=tuple(new), repeats=repeats, rejected=batch.rejected)


@requires(Permission.REQUEST_EXTRACT)
def extract(
    conn: sqlite3.Connection, principal: Principal, request_id: int, *, extractor: Extractor
) -> Extraction:
    """Extract facts from a stored request and record them.

    The extractor runs before any transaction opens: a model call can take
    seconds, and must not hold the database's write lock while it does.
    """
    request = _requests.get_request(conn, request_id)
    email = EmailText(sender=request.sender, subject=request.subject, body=request.body)
    record = extract_email(extractor, email)
    record_extraction(conn, request_id, record, actor=principal.name)
    return record


@requires(Permission.REQUEST_ASSESS)
def assess(conn: sqlite3.Connection, principal: Principal, request_id: int) -> AssessmentRecord:
    """Score the latest extraction and build its questionnaire (ADR-0005).

    Raises NotExtractedError if the request has not been extracted yet.
    """
    _requests.get_request(conn, request_id)  # NotFoundError for a missing request
    return assess_request(conn, request_id, actor=principal.name)


@requires(Permission.ACTION_PROPOSE)
def propose(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    request_id: int,
    kind: str,
    payload: dict[str, Any],
) -> ProposedAction:
    """Queue an action for review. The payload must fit its kind's schema
    (M6-REQ-02a); it is stored in its validated form, which is what the
    reviewer sees and what is later sent (ADR-0012)."""
    parsed = parse_payload(kind, payload)
    return _actions.propose_action(
        conn,
        request_id=request_id,
        kind=kind,
        payload=parsed.model_dump(mode="json"),
        proposed_by=principal.name,
    )


@requires(Permission.ACTION_PROPOSE)
def plan(
    conn: sqlite3.Connection, principal: Principal, request_id: int
) -> tuple[ProposedAction, ProposedAction]:
    """Turn an assessed request into its two proposals: the questionnaire
    email to the requester, then the ticket (M6-REQ-01).

    Both proposals and the move to ``in_review`` commit together or not at
    all, and the move is version-checked, so a request is planned once even
    if two agents try (M6-REQ-01d). The drafts use the facts the assessment
    scored, not a newer extraction.

    Raises ConflictError if the request is no longer ``received``, and
    NotAssessedError if it has no assessment.
    """
    request = _requests.get_request(conn, request_id)
    if request.status is not RequestStatus.RECEIVED:
        raise ConflictError("request", request_id, request.version, request.version, request.status)
    record = latest_assessment(conn, request_id)
    if record is None:
        raise NotAssessedError(request_id)
    facts = get_extraction(conn, record.extraction_id).facts
    email = draft_email(request, facts, record)
    ticket = draft_ticket(request, facts, record)
    with _transaction(conn):
        proposals = (
            _actions.propose_action(
                conn,
                request_id=request_id,
                kind=ActionKind.SEND_EMAIL,
                payload=email.model_dump(mode="json"),
                proposed_by=principal.name,
            ),
            _actions.propose_action(
                conn,
                request_id=request_id,
                kind=ActionKind.CREATE_TICKET,
                payload=ticket.model_dump(mode="json"),
                proposed_by=principal.name,
            ),
        )
        _requests.set_request_status(
            conn,
            request_id,
            expected_version=request.version,
            status=RequestStatus.IN_REVIEW,
            actor=principal.name,
        )
    return proposals


@requires(Permission.ACTION_DECIDE)
def decide(
    conn: sqlite3.Connection,
    principal: Principal,
    action_id: int,
    *,
    expected_version: int,
    decision: ActionStatus,
    note: str | None = None,
) -> ProposedAction:
    """Approve or reject. A principal deciding its own proposal is refused by
    the database whatever its role (ADR-0001 rule 2)."""
    return _actions.decide_action(
        conn,
        action_id,
        expected_version=expected_version,
        decision=decision,
        decided_by=principal.name,
        note=note,
    )


@requires(Permission.ACTION_EXECUTE)
def execute(
    conn: sqlite3.Connection,
    principal: Principal,
    action_id: int,
    *,
    expected_version: int,
    connectors: Connectors,
) -> ProposedAction:
    """Carry out an approved action through the connectors (ADR-0001 rule 3).

    Claims it first, so of two executors only one acts; sends the stored
    payload as approved; records the outcome (ADR-0012). Raises
    ConflictError, and calls nothing, if the action is not approved at
    ``expected_version``.
    """
    return execute_action(
        conn,
        action_id,
        expected_version=expected_version,
        connectors=connectors,
        actor=principal.name,
    )


@requires(Permission.ACTION_DECIDE)
def resolve(
    conn: sqlite3.Connection,
    principal: Principal,
    action_id: int,
    *,
    expected_version: int,
    happened: bool,
    note: str | None = None,
) -> ProposedAction:
    """A reviewer settles an unknown outcome after checking the other system:
    it happened (executed), or it did not (approved, to be carried out again)."""
    return _actions.resolve_action(
        conn,
        action_id,
        expected_version=expected_version,
        happened=happened,
        actor=principal.name,
        note=note,
    )


STALE_AFTER = timedelta(minutes=15)

# One definition for both ways a request closes (ADR-0018, ADR-0019).
OPEN_ACTION_STATUSES = _actions.OPEN_ACTION_STATUSES
CLOSE_REASON_MAX = 2000


@requires(Permission.REQUEST_CLOSE)
def close_request(
    conn: sqlite3.Connection,
    principal: Principal,
    request_id: int,
    *,
    expected_version: int,
    reason: str,
) -> VendorRequest:
    """Close a request in review by hand, with a reason (ADR-0018).

    Refused while any proposal on it is open, naming each, so the reviewer
    decides or settles it first. The check and the close share one
    transaction, so an approval committed at the same moment cannot slip
    between them.
    """
    reason = reason.strip() if isinstance(reason, str) else ""
    if not 1 <= len(reason) <= CLOSE_REASON_MAX:
        raise CloseRefused(f"give a reason of 1 to {CLOSE_REASON_MAX} characters")
    with _transaction(conn):
        request = _requests.get_request(conn, request_id)
        if request.status != RequestStatus.IN_REVIEW:
            raise CloseRefused(
                f"{request_ref(request_id)} is {request.status.value.replace('_', ' ')};"
                " only a request in review can be closed by hand"
            )
        open_actions = [
            a
            for a in _actions.actions_for_request(conn, request_id)
            if a.status in OPEN_ACTION_STATUSES
        ]
        if open_actions:
            listed = ", ".join(f"{action_ref(a.id)} ({a.status.value})" for a in open_actions)
            raise CloseRefused(
                f"{request_ref(request_id)} still has open proposals: {listed};"
                " decide or settle them first"
            )
        return _requests.set_request_status(
            conn,
            request_id,
            expected_version=expected_version,
            status=RequestStatus.CLOSED,
            actor=principal.name,
            reason={"closed_by_hand": True, "reason": reason},
        )


@requires(Permission.ACTION_EXECUTE)
def recover_stale(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    older_than: timedelta = STALE_AFTER,
    now: datetime | None = None,
) -> list[ProposedAction]:
    """Move claims older than ``older_than`` to unknown (M6-REQ-04c).

    Generous by default: a claim is normally finished within seconds, and
    this only ever moves an action to the safe side.
    """
    cutoff = (now or datetime.now(UTC)) - older_than
    return _actions.expire_claims(
        conn, claimed_before=cutoff.isoformat(timespec="microseconds"), actor=principal.name
    )


@requires(Permission.REQUEST_TRACK)
def track(conn: sqlite3.Connection, principal: Principal, *, tickets: TicketSystem) -> TrackReport:
    """Read each filed ticket on an open request, and close the request when
    its ticket is resolved, closed or cancelled and nothing on it is still
    in flight (M6-REQ-06, ADR-0019)."""
    return track_tickets(conn, tickets, actor=principal.name)


@requires(Permission.QUEUE_VIEW)
def view_requests(
    conn: sqlite3.Connection, principal: Principal, *, status: RequestStatus, limit: int = 100
) -> list[VendorRequest]:
    return _requests.list_requests(conn, status, limit=limit)


@requires(Permission.QUEUE_VIEW)
def view_actions(
    conn: sqlite3.Connection, principal: Principal, *, status: ActionStatus, limit: int = 100
) -> list[ProposedAction]:
    return _actions.list_actions(conn, status, limit=limit)


@dataclass(frozen=True)
class RequestDetail:
    """One request with what is known about it: its latest extraction and
    assessment, if any, and every action proposed for it."""

    request: VendorRequest
    extraction: Extraction | None
    assessment: AssessmentRecord | None
    actions: tuple[ProposedAction, ...]


@requires(Permission.QUEUE_VIEW)
def view_request(conn: sqlite3.Connection, principal: Principal, request_id: int) -> RequestDetail:
    """Raises NotFoundError for a missing request (M7-REQ-01c)."""
    return RequestDetail(
        request=_requests.get_request(conn, request_id),
        extraction=latest_extraction(conn, request_id),
        assessment=latest_assessment(conn, request_id),
        actions=tuple(_actions.actions_for_request(conn, request_id)),
    )


@requires(Permission.QUEUE_VIEW)
def view_action(conn: sqlite3.Connection, principal: Principal, action_id: int) -> ProposedAction:
    """Raises NotFoundError for a missing action (M7-REQ-01c)."""
    return _actions.get_action(conn, action_id)


@requires(Permission.QUEUE_VIEW)
def view_monitor(conn: sqlite3.Connection, principal: Principal) -> Monitor:
    """Requests by status, open requests by tier, and how long the oldest
    pending proposal has waited (M8-REQ-04a)."""
    return monitor(conn)


@requires(Permission.QUEUE_VIEW)
def view_queue(
    conn: sqlite3.Connection, principal: Principal, *, limit: int = 100
) -> list[ProposedAction]:
    return _actions.list_pending_actions(conn, limit=limit)


@requires(Permission.AUDIT_VIEW)
def view_audit(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
) -> list[AuditEntry]:
    return _audit.list_audit(conn, entity_type=entity_type, entity_id=entity_id)


@requires(Permission.AUDIT_VIEW)
def view_recent_audit(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
    before: int | None = None,
    limit: int = 100,
) -> list[AuditEntry]:
    """The audit log newest first, a page at a time (M8-REQ-05a)."""
    return _audit.recent_audit(
        conn, entity_type=entity_type, entity_id=entity_id, before=before, limit=limit
    )


# Principals and keys ----------------------------------------------------------


@requires(Permission.PRINCIPAL_MANAGE)
def create_principal(
    conn: sqlite3.Connection, principal: Principal, *, name: str, role: Role
) -> Principal:
    return _principals.create_principal(conn, name=name, role=role, actor=principal.name)


@requires(Permission.PRINCIPAL_MANAGE)
def issue_key(
    conn: sqlite3.Connection,
    principal: Principal,
    principal_id: int,
    *,
    lifetime_days: int = _principals.DEFAULT_KEY_LIFETIME_DAYS,
) -> IssuedKey:
    return _principals.issue_key(
        conn, principal_id, actor=principal.name, lifetime_days=lifetime_days
    )


@requires(Permission.PRINCIPAL_MANAGE)
def revoke_key(
    conn: sqlite3.Connection,
    principal: Principal,
    key_id: int,
    *,
    expected_version: int,
    now: datetime | None = None,
) -> ApiKey:
    """Revoke a key, unless it is the acting principal's last working one
    (ADR-0017). Working means not revoked and not expired (ADR-0022): an
    expired key beside it is not a second way in, and revoking an expired
    key takes nothing away. The check and the revocation share one
    transaction, so two revocations at once cannot both see a second key
    that one of them is about to revoke."""
    with _transaction(conn):
        key = _principals.get_api_key(conn, key_id)
        if (
            key.principal_id == principal.id
            and key.working(_principals.stamp(now))
            and _principals.working_key_count(conn, principal.id, now=now) == 1
        ):
            raise _principals.LockoutRefused(
                f"key {key.prefix} is {principal.name}'s last working key; issue another"
                " before revoking it"
            )
        return _principals.revoke_key(
            conn, key_id, expected_version=expected_version, actor=principal.name
        )


@requires(Permission.PRINCIPAL_MANAGE)
def deactivate_principal(
    conn: sqlite3.Connection, principal: Principal, principal_id: int, *, expected_version: int
) -> Principal:
    """Deactivate a principal other than the one acting (ADR-0017)."""
    if principal_id == principal.id:
        raise _principals.LockoutRefused(
            f"{principal.name} cannot deactivate itself; another administrator has to"
        )
    return _principals.deactivate_principal(
        conn, principal_id, expected_version=expected_version, actor=principal.name
    )


@requires(Permission.PRINCIPAL_MANAGE)
def view_principals(
    conn: sqlite3.Connection, principal: Principal
) -> list[_principals.PrincipalKeys]:
    """Every principal with its keys, by prefix; never a hash or a raw key."""
    return _principals.list_principals_with_keys(conn)


@requires(Permission.PRINCIPAL_MANAGE)
def find_principal(conn: sqlite3.Connection, principal: Principal, name: str) -> Principal:
    return _principals.get_principal_by_name(conn, name)


@requires(Permission.PRINCIPAL_MANAGE)
def find_api_key(conn: sqlite3.Connection, principal: Principal, prefix: str) -> ApiKey:
    return _principals.get_api_key_by_prefix(conn, prefix)


# Single sign-on (M13) -----------------------------------------------------------


@requires(Permission.PRINCIPAL_MANAGE)
def issue_enrolment_code(
    conn: sqlite3.Connection, principal: Principal, principal_id: int
) -> _identities.IssuedEnrolmentCode:
    """A one-time code that lets a person's next Microsoft sign-in link to
    ``principal_id``. Cancels any code still open for it (M13-REQ-05a)."""
    return _identities.issue_enrolment_code(conn, principal_id, actor=principal.name)


@requires(Permission.PRINCIPAL_MANAGE)
def view_links(
    conn: sqlite3.Connection, principal: Principal
) -> dict[int, _identities.PrincipalIdentity]:
    """Every live link, by the principal it belongs to (M13-REQ-05e)."""
    rows = conn.execute("SELECT id FROM principal_identities WHERE unlinked_at IS NULL")
    links = (_identities.get_identity(conn, row["id"]) for row in rows.fetchall())
    return {link.principal_id: link for link in links}


@requires(Permission.PRINCIPAL_MANAGE)
def unlink_identity(
    conn: sqlite3.Connection, principal: Principal, identity_id: int, *, expected_version: int
) -> _identities.PrincipalIdentity:
    """End a link. The person's dashboard sessions stop on their next
    request; their principal and history stay (M13-REQ-05d)."""
    return _identities.unlink_identity(
        conn, identity_id, expected_version=expected_version, actor=principal.name
    )
