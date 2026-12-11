"""Storing extraction results: insert-only history, newest is current."""

from __future__ import annotations

import sqlite3

from countersign.db.audit import append_audit
from countersign.db.connection import transaction, utc_now
from countersign.db.errors import NotFoundError
from countersign.extraction.facts import Extraction, VendorFacts


def record_extraction(
    conn: sqlite3.Connection, request_id: int, record: Extraction, *, actor: str
) -> int:
    """Store one result and audit it in the same transaction; return its id."""
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO extractions (request_id, extractor, model, facts, fallback_reason,"
            " rejected_vendor_name, created_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                request_id,
                record.extractor,
                record.model,
                record.facts.model_dump_json(),
                record.fallback_reason,
                record.rejected_vendor_name,
                actor,
                utc_now(),
            ),
        ).fetchone()
        append_audit(
            conn,
            actor=actor,
            action="request.extracted",
            entity_type="request",
            entity_id=request_id,
            detail={
                "extraction_id": row["id"],
                "extractor": record.extractor,
                "model": record.model,
                "fell_back": record.fallback_reason is not None,
                "rejected_vendor_name": record.rejected_vendor_name,
            },
        )
    return row["id"]


def latest_extraction(conn: sqlite3.Connection, request_id: int) -> Extraction | None:
    found = latest_extraction_with_id(conn, request_id)
    return found[1] if found else None


def get_extraction(conn: sqlite3.Connection, extraction_id: int) -> Extraction:
    """One stored extraction by id, such as the one an assessment cites."""
    row = conn.execute("SELECT * FROM extractions WHERE id = ?", (extraction_id,)).fetchone()
    if row is None:
        raise NotFoundError("extraction", extraction_id)
    return _from_row(row)


def latest_extraction_with_id(
    conn: sqlite3.Connection, request_id: int
) -> tuple[int, Extraction] | None:
    """The newest extraction and its row id, which an assessment cites."""
    row = conn.execute(
        "SELECT * FROM extractions WHERE request_id = ? ORDER BY id DESC LIMIT 1",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    return row["id"], _from_row(row)


def _from_row(row: sqlite3.Row) -> Extraction:
    return Extraction(
        facts=VendorFacts.model_validate_json(row["facts"]),
        extractor=row["extractor"],
        model=row["model"],
        fallback_reason=row["fallback_reason"],
        rejected_vendor_name=row["rejected_vendor_name"],
    )
