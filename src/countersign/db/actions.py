"""Proposed actions: what the agent wants to do, waiting for a person.

An action moves pending -> approved or rejected -> (if approved) executed.
Every move is version-checked (ADR-0003) and audited in the same
transaction (ADR-0004). The database refuses a decision by the principal
that proposed the action (ADR-0001); the permission checks in M2 and M6 sit
above that floor.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.errors import NotFoundError, SelfApprovalError
from countersign.db.models import ActionStatus, ProposedAction
from countersign.db.requests import get_request

ENTITY = "action"

# The approval queue. ix_actions_queue (status, created_at, id) serves both
# the filter and the order, so the database neither scans the table nor sorts.
# A test checks the plan of exactly this statement (M1-REQ-05b).
QUEUE_SQL = (
    "SELECT * FROM proposed_actions WHERE status = 'pending' ORDER BY created_at, id LIMIT ?"
)

DECISIONS = frozenset({ActionStatus.APPROVED, ActionStatus.REJECTED})


def propose_action(
    conn: sqlite3.Connection,
    *,
    request_id: int,
    kind: str,
    payload: dict[str, Any],
    proposed_by: str,
) -> ProposedAction:
    """Queue an action for review. It does nothing until a person approves it."""
    now = utc_now()
    with transaction(conn):
        get_request(conn, request_id)  # NotFoundError beats a bare FOREIGN KEY error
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


def mark_executed(
    conn: sqlite3.Connection,
    action_id: int,
    *,
    expected_version: int,
    actor: str,
) -> ProposedAction:
    """Record that an approved action has been carried out.

    Only an approved action can be executed: the status condition in the
    WHERE clause makes executing a pending or rejected action a conflict.
    The previous prototype left this write unguarded (ADR-0003).
    """
    with transaction(conn):
        row = conn.execute(
            "UPDATE proposed_actions"
            " SET status = 'executed', version = version + 1, updated_at = ?"
            " WHERE id = ? AND version = ? AND status = 'approved'"
            " RETURNING *",
            (utc_now(), action_id, expected_version),
        ).fetchone()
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
            action="action.executed",
            entity_type=ENTITY,
            entity_id=action_id,
            detail={"version": action.version},
        )
    return action
