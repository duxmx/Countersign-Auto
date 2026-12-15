"""Proposed actions: what the agent wants to do, waiting for a person.

The lifecycle (ADR-0012)::

    pending -> approved | rejected
    approved -> executing                      (an executor's claim)
    executing -> executed | failed | unknown   (the outcome)
    executing -> approved                      (released: certainly not done)
    unknown -> executed | approved             (a person settles it)

Every move is version-checked (ADR-0003) and audited in the same
transaction (ADR-0004). The database refuses a decision by the principal
that proposed the action (ADR-0001), any transition outside the list above,
and any change to what was proposed (ADR-0012); the permission checks sit
above that floor.
"""

from __future__ import annotations

import json
import sqlite3
from enum import StrEnum
from typing import Any

from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.errors import (
    ConflictError,
    NotFoundError,
    RequestClosedError,
    SelfApprovalError,
)
from countersign.db.models import ActionStatus, ProposedAction, RequestStatus
from countersign.db.requests import get_request

ENTITY = "action"

# The approval queue. ix_actions_queue (status, created_at, id) serves both
# the filter and the order, so the database neither scans the table nor sorts.
# A test checks the plan of exactly this statement (M1-REQ-05b).
QUEUE_SQL = (
    "SELECT * FROM proposed_actions WHERE status = 'pending' ORDER BY created_at, id LIMIT ?"
)

# Actions in one status, oldest first. Served by ix_actions_queue like the
# approval queue; the agent reads approved actions with it.
STATUS_SQL = "SELECT * FROM proposed_actions WHERE status = ? ORDER BY created_at, id LIMIT ?"
REQUEST_SQL = "SELECT * FROM proposed_actions WHERE request_id = ? ORDER BY id"

DECISIONS = frozenset({ActionStatus.APPROVED, ActionStatus.REJECTED})

# Proposals that may still change or still reach another system. Closing a
# request over one, by hand or by ticket, would leave work in flight on a
# case the record calls closed (ADR-0018, ADR-0019).
OPEN_ACTION_STATUSES = frozenset(
    {ActionStatus.PENDING, ActionStatus.APPROVED, ActionStatus.EXECUTING, ActionStatus.UNKNOWN}
)


class Outcome(StrEnum):
    """How an execution attempt ended, and the status it leads to."""

    EXECUTED = "executed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    # The call certainly did not happen; the action goes back to approved.
    RELEASED = "approved"


def propose_action(
    conn: sqlite3.Connection,
    *,
    request_id: int,
    kind: str,
    payload: dict[str, Any],
    proposed_by: str,
) -> ProposedAction:
    """Queue an action for review. It does nothing until a person approves it.

    Refused for a closed request, however it was closed (M11-REQ-04a): an
    approved action is carried out whatever its request's status, so a
    proposal there could still be sent about a case the record calls closed.
    """
    now = utc_now()
    with transaction(conn):
        # NotFoundError beats a bare FOREIGN KEY error.
        if get_request(conn, request_id).status == RequestStatus.CLOSED:
            raise RequestClosedError(request_id)
        row = conn.execute(
            "INSERT INTO proposed_actions"
            " (request_id, kind, payload, proposed_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
            (request_id, kind, json.dumps(payload), proposed_by, now, now),
        ).fetchone()
        action = ProposedAction.from_row(row)
        append_audit(
            conn,
            actor=proposed_by,
            action="action.proposed",
            entity_type=ENTITY,
            entity_id=action.id,
            detail={"request_id": request_id, "kind": kind},
        )
    return action


def list_pending_actions(conn: sqlite3.Connection, *, limit: int = 100) -> list[ProposedAction]:
    """The approval queue: pending actions, oldest first, so none waits forever."""
    return [ProposedAction.from_row(r) for r in conn.execute(QUEUE_SQL, (limit,))]


def list_actions(
    conn: sqlite3.Connection, status: ActionStatus, *, limit: int = 100
) -> list[ProposedAction]:
    """Actions in ``status``, oldest first."""
    return [
        ProposedAction.from_row(r)
        for r in conn.execute(STATUS_SQL, (ActionStatus(status).value, limit))
    ]


def actions_for_request(conn: sqlite3.Connection, request_id: int) -> list[ProposedAction]:
    """Every action proposed for one request, in the order proposed."""
    return [ProposedAction.from_row(r) for r in conn.execute(REQUEST_SQL, (request_id,))]


def executed_tickets_on_open_requests(conn: sqlite3.Connection) -> list[ProposedAction]:
    """Executed ticket actions whose request is still in review: the
    tickets whose status the agent should check."""
    rows = conn.execute(
        "SELECT a.* FROM proposed_actions AS a"
        " JOIN vendor_requests AS r ON r.id = a.request_id"
        " WHERE a.status = 'executed' AND a.kind = 'create_ticket' AND r.status = 'in_review'"
        " ORDER BY a.id"
    )
    return [ProposedAction.from_row(r) for r in rows]


def get_action(conn: sqlite3.Connection, action_id: int) -> ProposedAction:
    row = conn.execute("SELECT * FROM proposed_actions WHERE id = ?", (action_id,)).fetchone()
    if row is None:
        raise NotFoundError(ENTITY, action_id)
    return ProposedAction.from_row(row)


def decide_action(
    conn: sqlite3.Connection,
    action_id: int,
    *,
    expected_version: int,
    decision: ActionStatus,
    decided_by: str,
    note: str | None = None,
) -> ProposedAction:
    """Approve or reject a pending action the caller read at ``expected_version``.

    Raises ConflictError if another reviewer decided first, NotFoundError if
    there is no such action, and SelfApprovalError if ``decided_by`` proposed it.
    """
    decision = ActionStatus(decision)
    if decision not in DECISIONS:
        raise ValueError(f"a decision is approved or rejected, not {decision.value}")
    now = utc_now()
    with transaction(conn):
        try:
            row = conn.execute(
                "UPDATE proposed_actions"
                " SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?,"
                " version = version + 1, updated_at = ?"
                " WHERE id = ? AND version = ? AND status = 'pending'"
                " RETURNING *",
                (decision, decided_by, now, note, now, action_id, expected_version),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            if "no_self_approval" in str(exc):
                raise SelfApprovalError(action_id, decided_by) from exc
            raise
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="proposed_actions",
                entity_type=ENTITY,
                entity_id=action_id,
                expected_version=expected_version,
            )
        action = ProposedAction.from_row(row)
        append_audit(
            conn,
            actor=decided_by,
            action=f"action.{decision.value}",
            entity_type=ENTITY,
            entity_id=action_id,
            detail={"version": action.version, "note": note},
        )
    return action


def claim_action(
    conn: sqlite3.Connection, action_id: int, *, expected_version: int, actor: str
) -> ProposedAction:
    """Take an approved action for execution, before any external call.

    Version-checked, so of two executors that read the same approval only
    one claim succeeds; the other gets ConflictError and calls nothing
    (ADR-0012). A pending or rejected action cannot be claimed.
    """
    now = utc_now()
    with transaction(conn):
        row = conn.execute(
            "UPDATE proposed_actions"
            " SET status = 'executing', claimed_by = ?, claimed_at = ?,"
            " version = version + 1, updated_at = ?"
            " WHERE id = ? AND version = ? AND status = 'approved'"
            " RETURNING *",
            (actor, now, now, action_id, expected_version),
        ).fetchone()
        return _audited(conn, row, action_id, expected_version, actor, "action.claimed", {})


def finish_action(
    conn: sqlite3.Connection,
    action_id: int,
    *,
    expected_version: int,
    outcome: Outcome,
    actor: str,
    result: dict[str, Any] | None = None,
    detail: str | None = None,
) -> ProposedAction:
    """Record how an execution attempt ended.

    Only an executing action can finish. A release clears the claim so the
    action can be claimed again; every other outcome keeps it as a record of
    who acted.
    """
    outcome = Outcome(outcome)
    now = utc_now()
    with transaction(conn):
        row = conn.execute(
            "UPDATE proposed_actions"
            " SET status = :status, result = :result, outcome_detail = :detail,"
            " executed_at = CASE WHEN :status = 'executed' THEN :now ELSE NULL END,"
            " claimed_by = CASE WHEN :status = 'approved' THEN NULL ELSE claimed_by END,"
            " claimed_at = CASE WHEN :status = 'approved' THEN NULL ELSE claimed_at END,"
            " version = version + 1, updated_at = :now"
            " WHERE id = :id AND version = :version AND status = 'executing'"
            " RETURNING *",
            {
                "status": outcome.value,
                "result": json.dumps(result or {}),
                "detail": detail,
                "now": now,
                "id": action_id,
                "version": expected_version,
            },
        ).fetchone()
        audit_action = (
            "action.released" if outcome is Outcome.RELEASED else f"action.{outcome.value}"
        )
        return _audited(
            conn, row, action_id, expected_version, actor, audit_action, {"detail": detail}
        )


def resolve_action(
    conn: sqlite3.Connection,
    action_id: int,
    *,
    expected_version: int,
    happened: bool,
    actor: str,
    note: str | None = None,
) -> ProposedAction:
    """A person settles an unknown outcome: it happened (executed), or it did
    not (approved, to be carried out again)."""
    status = "executed" if happened else "approved"
    now = utc_now()
    with transaction(conn):
        row = conn.execute(
            "UPDATE proposed_actions"
            " SET status = :status,"
            " executed_at = CASE WHEN :status = 'executed' THEN :now ELSE NULL END,"
            " claimed_by = CASE WHEN :status = 'approved' THEN NULL ELSE claimed_by END,"
            " claimed_at = CASE WHEN :status = 'approved' THEN NULL ELSE claimed_at END,"
            " version = version + 1, updated_at = :now"
            " WHERE id = :id AND version = :version AND status = 'unknown'"
            " RETURNING *",
            {"status": status, "now": now, "id": action_id, "version": expected_version},
        ).fetchone()
        return _audited(
            conn,
            row,
            action_id,
            expected_version,
            actor,
            "action.resolved",
            {"happened": happened, "note": note},
        )


def expire_claims(
    conn: sqlite3.Connection, *, claimed_before: str, actor: str
) -> list[ProposedAction]:
    """Move claims older than ``claimed_before`` to unknown.

    An executor that died mid-call leaves its claim behind. The call may
    have happened, so the action becomes unknown for a person to settle,
    never approved to run again (ADR-0012). A claim finished by its executor
    while this runs is skipped, not overwritten.
    """
    stale = conn.execute(
        "SELECT id, version FROM proposed_actions"
        " WHERE status = 'executing' AND claimed_at < ? ORDER BY id",
        (claimed_before,),
    ).fetchall()
    expired = []
    for row in stale:
        try:
            expired.append(
                finish_action(
                    conn,
                    row["id"],
                    expected_version=row["version"],
                    outcome=Outcome.UNKNOWN,
                    actor=actor,
                    detail="claim expired: the executor stopped before recording an outcome",
                )
            )
        except ConflictError:
            continue
    return expired


def _audited(
    conn: sqlite3.Connection,
    row: sqlite3.Row | None,
    action_id: int,
    expected_version: int,
    actor: str,
    audit_action: str,
    detail: dict[str, Any],
) -> ProposedAction:
    """Finish a version-checked transition: explain a miss, or audit the hit.

    Must be called inside the transaction that ran the UPDATE, so the audit
    entry commits or rolls back with it.
    """
    if row is None:
        raise_for_unmatched_update(
            conn,
            table="proposed_actions",
            entity_type=ENTITY,
            entity_id=action_id,
            expected_version=expected_version,
        )
    action = ProposedAction.from_row(row)
    append_audit(
        conn,
        actor=actor,
        action=audit_action,
        entity_type=ENTITY,
        entity_id=action_id,
        detail={"version": action.version, "status": action.status.value, **detail},
    )
    return action
