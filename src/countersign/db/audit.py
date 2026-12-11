"""The audit log: who did what to which record, and when.

Append-only (ADR-0004). This module only inserts and reads; the database
triggers in migration 0001 reject any UPDATE or DELETE, so the rule holds
even for code that does not go through here. A mistake is corrected by
appending a new entry, never by editing an old one.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from countersign.db.connection import utc_now
from countersign.db.models import AuditEntry


def append_audit(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: int,
    detail: dict[str, Any] | None = None,
) -> AuditEntry:
    """Record one event and return it.

    Callers that change state call this inside the same ``transaction()`` as
    the change, so the two commit or roll back together (M1-REQ-04c).
    """
    row = conn.execute(
        "INSERT INTO audit_log (occurred_at, actor, action, entity_type, entity_id, detail)"
        " VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
        (utc_now(), actor, action, entity_type, entity_id, json.dumps(detail or {})),
    ).fetchone()
    return AuditEntry.from_row(row)


def list_audit(
    conn: sqlite3.Connection,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
) -> list[AuditEntry]:
    """Entries oldest first, optionally for one record only."""
    if (entity_type is None) != (entity_id is None):
        raise ValueError("give both entity_type and entity_id, or neither")
    if entity_type is None:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id")
    else:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE entity_type = ? AND entity_id = ? ORDER BY id",
            (entity_type, entity_id),
        )
    return [AuditEntry.from_row(r) for r in rows]
