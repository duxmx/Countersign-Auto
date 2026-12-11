"""Vendor requests: one row per inbound email.

Ingestion is idempotent on the mail system's message ID (ADR-0002), and the
status update is version-checked (ADR-0003). Both write their audit entry in
the same transaction as the change (ADR-0004).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.errors import NotFoundError
from countersign.db.models import IngestResult, RequestStatus, VendorRequest

ENTITY = "request"


def ingest_request(
    conn: sqlite3.Connection,
    *,
    source_message_id: str,
    sender: str,
    subject: str,
    body: str,
    received_at: str,
    actor: str,
) -> IngestResult:
    """Store an inbound email once, however many times it is delivered.

    Polling a mailbox is at-least-once, so the same message can arrive again
    after a crash. The UNIQUE column makes a repeat a no-op: the existing
    request comes back with ``created=False`` and nothing is audited, because
    nothing happened.
    """
    now = utc_now()
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO vendor_requests"
            " (source_message_id, sender, subject, body, received_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (source_message_id) DO NOTHING"
            " RETURNING *",
            (source_message_id, sender, subject, body, received_at, now, now),
        ).fetchone()
        if row is None:
            existing = conn.execute(
                "SELECT * FROM vendor_requests WHERE source_message_id = ?",
                (source_message_id,),
            ).fetchone()
            return IngestResult(VendorRequest.from_row(existing), created=False)
        request = VendorRequest.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="request.ingested",
            entity_type=ENTITY,
            entity_id=request.id,
            detail={"source_message_id": source_message_id},
        )
    return IngestResult(request, created=True)


def list_requests(
    conn: sqlite3.Connection, status: RequestStatus, *, limit: int = 100
) -> list[VendorRequest]:
    """Requests in ``status``, oldest first (served by ix_requests_status)."""
    rows = conn.execute(
        "SELECT * FROM vendor_requests WHERE status = ? ORDER BY id LIMIT ?",
        (RequestStatus(status).value, limit),
    )
    return [VendorRequest.from_row(r) for r in rows]


def latest_received_at(conn: sqlite3.Connection) -> datetime | None:
    """When the newest stored request was received, or None to fetch all.

    The mailbox poll starts here (M5-REQ-07). Only ISO-shaped values count;
    if the newest of those cannot be read, None makes the next poll fetch
    everything, which costs time but never loses a message, because
    ingestion ignores repeats. Polled messages are stored in UTC, so their
    values sort in time order. A value written by another path with another
    offset can sort out of time order; the answer is then still the time of
    a stored message, never later than the newest, so the poll fetches more
    rather than less.
    """
    row = conn.execute(
        "SELECT MAX(received_at) FROM vendor_requests"
        " WHERE received_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*'"
    ).fetchone()
    if row is None or row[0] is None:
        return None
    try:
        value = datetime.fromisoformat(row[0])
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def get_request(conn: sqlite3.Connection, request_id: int) -> VendorRequest:
    row = conn.execute("SELECT * FROM vendor_requests WHERE id = ?", (request_id,)).fetchone()
    if row is None:
        raise NotFoundError(ENTITY, request_id)
    return VendorRequest.from_row(row)


def set_request_status(
    conn: sqlite3.Connection,
    request_id: int,
    *,
    expected_version: int,
    status: RequestStatus,
    actor: str,
    reason: dict[str, Any] | None = None,
) -> VendorRequest:
    """Move a request to ``status`` if it is still at ``expected_version``.

    ``reason`` is added to the audit entry, to say what prompted the change.

    Raises ConflictError if someone changed it since the caller read it, and
    NotFoundError if it does not exist.
    """
    status = RequestStatus(status)
    with transaction(conn):
        row = conn.execute(
            "UPDATE vendor_requests"
            " SET status = ?, version = version + 1, updated_at = ?"
            " WHERE id = ? AND version = ?"
            " RETURNING *",
            (status, utc_now(), request_id, expected_version),
        ).fetchone()
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="vendor_requests",
                entity_type=ENTITY,
                entity_id=request_id,
                expected_version=expected_version,
            )
        request = VendorRequest.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="request.status_changed",
            entity_type=ENTITY,
            entity_id=request_id,
            detail={"status": status.value, "version": request.version, **(reason or {})},
        )
    return request
