"""Counts for request monitoring (M8-REQ-04a), each one indexed query."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from countersign.db.models import RequestStatus

OPEN = (RequestStatus.RECEIVED.value, RequestStatus.IN_REVIEW.value)
STATUS_COUNTS_SQL = "SELECT status, COUNT(*) AS n FROM vendor_requests GROUP BY status"
OPEN_TIERS_SQL = (
    "SELECT COALESCE(a.tier, 'NOT ASSESSED') AS tier, COUNT(*) AS n"
    " FROM vendor_requests AS r"
    " LEFT JOIN assessments AS a ON a.id ="
    " (SELECT MAX(id) FROM assessments WHERE request_id = r.id)"
    " WHERE r.status IN (?, ?) GROUP BY 1"
)
OLDEST_PENDING_SQL = (
    "SELECT created_at FROM proposed_actions WHERE status = 'pending'"
    " ORDER BY created_at, id LIMIT 1"
)
# The dashboard's rail shows this on every page, so it must stay an index
# count, never a table scan.
PENDING_COUNT_SQL = "SELECT COUNT(*) AS n FROM proposed_actions WHERE status = 'pending'"


@dataclass(frozen=True)
class Monitor:
    by_status: dict[str, int]
    open_by_tier: dict[str, int]
    oldest_pending_at: str | None
    pending_actions: int = 0


def monitor(conn: sqlite3.Connection) -> Monitor:
    by_status = {s.value: 0 for s in RequestStatus}
    by_status |= {r["status"]: r["n"] for r in conn.execute(STATUS_COUNTS_SQL)}
    tiers = {r["tier"]: r["n"] for r in conn.execute(OPEN_TIERS_SQL, OPEN)}
    oldest = conn.execute(OLDEST_PENDING_SQL).fetchone()
    pending = conn.execute(PENDING_COUNT_SQL).fetchone()["n"]
    return Monitor(by_status, tiers, oldest["created_at"] if oldest else None, pending)
