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

# The kinds of record an entry can name. The dashboard's and the API's
# filters offer these and refuse anything else.
ENTITY_TYPES = ("request", "action", "principal", "api_key", "web_session")

# Detail values that came from outside the company: a message ID is a
# header the sender chose, and a rejected vendor name is what a model read
# from the email before the grounding check refused it (ADR-0008). Every
# surface marks them as outside text.
OUTSIDE_DETAIL_KEYS = frozenset({"source_message_id", "rejected_vendor_name"})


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


# The audit page reads newest first, a page at a time, from an id down.
# Keyset paging rather than OFFSET, so a deep page costs what the first does.
# The whole log walks the primary key backwards; one record's history walks
# ix_audit_entity (entity_type, entity_id, id) backwards. Neither sorts.
RECENT_SQL = "SELECT * FROM audit_log WHERE id < ? ORDER BY id DESC LIMIT ?"
RECENT_FOR_ENTITY_SQL = (
    "SELECT * FROM audit_log WHERE entity_type = ? AND entity_id = ? AND id < ?"
    " ORDER BY id DESC LIMIT ?"
)
NEWEST = 2**63 - 1


def recent_audit(
    conn: sqlite3.Connection,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
    before: int | None = None,
    limit: int = 100,
) -> list[AuditEntry]:
    """Up to ``limit`` entries older than entry ``before``, newest first,
    optionally for one record only."""
    if (entity_type is None) != (entity_id is None):
        raise ValueError("give both entity_type and entity_id, or neither")
    below = NEWEST if before is None else before
    if entity_type is None:
        rows = conn.execute(RECENT_SQL, (below, limit))
    else:
        rows = conn.execute(RECENT_FOR_ENTITY_SQL, (entity_type, entity_id, below, limit))
    return [AuditEntry.from_row(r) for r in rows]
