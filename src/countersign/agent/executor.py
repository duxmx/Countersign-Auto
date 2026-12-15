"""Carrying out an approved action (ADR-0001 rule 3, ADR-0012).

1. Claim it with a version-checked write. Only one executor can win, and the
   claim is committed before anything leaves the system.
2. Validate the stored payload again. One that no longer fits is recorded as
   failed, never sent half-understood.
3. Call the connector with the stored payload, exactly as approved, outside
   any database transaction.
4. Record the outcome by what the connector's error says about the world:

   ========================  ===========  ==========================================
   connector result          new status   because
   ========================  ===========  ==========================================
   success                   executed     it happened; the result is kept
   ``ConnectorRejected``     failed       the service refused; repeating will not help
   ``ConnectorUnavailable``  approved     it certainly did not happen; run it later
   ``OutcomeUnknown``        unknown      it may have happened; a person decides
   any other connector error unknown      not classified, so the safe side
   ========================  ===========  ==========================================

A bug in our own code is not caught. The claim then stays in place, and
``expire_claims`` later moves it to unknown, since the call may have gone
out before the bug.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from countersign.agent.payloads import (
    CreateTicketPayload,
    InvalidPayload,
    Payload,
    SendEmailPayload,
    parse_payload,
)
from countersign.connectors.errors import (
    ConnectorError,
    ConnectorRejected,
    ConnectorUnavailable,
)
from countersign.connectors.registry import Connectors
from countersign.db.actions import Outcome, claim_action, finish_action
from countersign.db.installation import ticket_key
from countersign.db.models import ProposedAction

log = logging.getLogger(__name__)


def execute_action(
    conn: sqlite3.Connection,
    action_id: int,
    *,
    expected_version: int,
    connectors: Connectors,
    actor: str,
) -> ProposedAction:
    """Claim, send and record one approved action; return it as recorded."""
    claimed = claim_action(conn, action_id, expected_version=expected_version, actor=actor)

    def finish(
        outcome: Outcome, *, result: dict[str, Any] | None = None, detail: str | None = None
    ) -> ProposedAction:
        done = finish_action(
            conn,
            action_id,
            expected_version=claimed.version,
            outcome=outcome,
            actor=actor,
            result=result,
            detail=detail,
        )
        log.info(
            "action executed" if outcome is Outcome.EXECUTED else "action not executed",
            extra={"action_id": action_id, "kind": claimed.kind, "status": done.status.value},
        )
        return done

    try:
        payload = parse_payload(claimed.kind, claimed.payload)
    except InvalidPayload as exc:
        return finish(Outcome.FAILED, detail=str(exc))

    try:
        result = _send(conn, action_id, payload, connectors)
    except ConnectorRejected as exc:
        return finish(Outcome.FAILED, detail=str(exc))
    except ConnectorUnavailable as exc:
        detail = str(exc)
        if exc.retry_after is not None:
            detail += f" (service asked to wait {exc.retry_after:.0f}s)"
        return finish(Outcome.RELEASED, detail=detail)
    except ConnectorError as exc:
        # OutcomeUnknown, UnexpectedResponse, and any kind added later.
        return finish(Outcome.UNKNOWN, detail=str(exc))
    return finish(Outcome.EXECUTED, result=result)


def _send(
    conn: sqlite3.Connection, action_id: int, payload: Payload, connectors: Connectors
) -> dict[str, Any]:
    if isinstance(payload, SendEmailPayload):
        connectors.mailbox.send(payload.to_outbound())
        return {"service": connectors.mailbox.service, "sent_to": list(payload.to)}
    if isinstance(payload, CreateTicketPayload):
        draft = payload.to_draft(ticket_key(conn, action_id))
        ticket = connectors.tickets.create_ticket(draft)
        return {
            "service": connectors.tickets.service,
            "ticket_id": ticket.id,
            "ticket_number": ticket.number,
            "ticket_status": ticket.status.value,
        }
    raise TypeError(f"no connector for {type(payload).__name__}")  # a bug, not an outcome
