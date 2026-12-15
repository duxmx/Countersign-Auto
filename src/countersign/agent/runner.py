"""One run of the agent (M6-REQ-07).

Each run does five things, in order, as the agent principal through the
guarded operations, so the agent holds no power the permission table does
not give it:

1. **Poll** the inbox into requests (idempotent, ADR-0002).
2. **Plan** each received request: extract, assess, propose the email and
   the ticket. Nothing is sent; both wait for a reviewer.
3. **Recover** claims left behind by a crash, as unknown (ADR-0012).
4. **Execute** each approved action through the connectors.
5. **Track** filed tickets and close finished requests.

Every step is safe to repeat, so running twice does no harm (M6-REQ-07c).
A failure with one item is recorded in the report and the run moves on;
only connector and data errors are caught this way. A bug in our own code
propagates, so it is seen rather than turned into a line in a report.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import timedelta

from countersign import operations as ops
from countersign.agent.tracking import TrackReport
from countersign.connectors.errors import ConnectorError
from countersign.connectors.registry import Connectors
from countersign.db.errors import DataError
from countersign.db.models import ActionStatus, Principal, ProposedAction, RequestStatus
from countersign.extraction.pipeline import Extractor

log = logging.getLogger(__name__)


@dataclass
class RunReport:
    polled: ops.PollResult | None = None
    planned: list[int] = field(default_factory=list)
    recovered: list[ProposedAction] = field(default_factory=list)
    executed: list[ProposedAction] = field(default_factory=list)
    tracked: TrackReport | None = None
    # One line per item that could not be handled, naming the step.
    problems: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        by_status: dict[str, int] = {}
        for action in self.executed:
            by_status[action.status.value] = by_status.get(action.status.value, 0) + 1
        return {
            "new_requests": len(self.polled.new) if self.polled else 0,
            "planned": len(self.planned),
            "recovered": len(self.recovered),
            "executed": by_status.get("executed", 0),
            "failed": by_status.get("failed", 0),
            "unknown": by_status.get("unknown", 0),
            "released": by_status.get("approved", 0),
            "closed": sum(t.request_closed for t in self.tracked.tickets) if self.tracked else 0,
            "held": sum(bool(t.waiting_on) for t in self.tracked.tickets) if self.tracked else 0,
            "problems": len(self.problems),
        }


class Agent:
    def __init__(
        self,
        conn: sqlite3.Connection,
        principal: Principal,
        connectors: Connectors,
        extractor: Extractor,
        *,
        stale_after: timedelta = ops.STALE_AFTER,
    ) -> None:
        self._conn = conn
        self._principal = principal
        self._connectors = connectors
        self._extractor = extractor
        self._stale_after = stale_after

    def run_once(self) -> RunReport:
        report = RunReport()
        conn, me = self._conn, self._principal

        try:
            report.polled = ops.poll_inbox(conn, me, mailbox=self._connectors.mailbox)
        except ConnectorError as exc:
            report.problems.append(f"poll: {exc}")

        for request in ops.view_requests(conn, me, status=RequestStatus.RECEIVED):
            try:
                ops.extract(conn, me, request.id, extractor=self._extractor)
                ops.assess(conn, me, request.id)
                ops.plan(conn, me, request.id)
            except DataError as exc:
                report.problems.append(f"plan request {request.id}: {exc}")
                continue
            report.planned.append(request.id)

        report.recovered = ops.recover_stale(conn, me, older_than=self._stale_after)

        for action in ops.view_actions(conn, me, status=ActionStatus.APPROVED):
            try:
                report.executed.append(
                    ops.execute(
                        conn,
                        me,
                        action.id,
                        expected_version=action.version,
                        connectors=self._connectors,
                    )
                )
            except DataError as exc:
                report.problems.append(f"execute action {action.id}: {exc}")

        report.tracked = ops.track(conn, me, tickets=self._connectors.tickets)
        report.problems += [
            f"track action {action_id}: {why}" for action_id, why in report.tracked.skipped
        ]

        log.info("agent run finished", extra=report.summary())
        for problem in report.problems:
            log.warning("agent run problem", extra={"problem": problem})
        return report
