"""The data layer: SQLite with versioned writes and an append-only audit log.

See ADR-0002 (idempotent ingestion), ADR-0003 (optimistic locking) and
ADR-0004 (append-only audit log).
"""

from __future__ import annotations

from countersign.db.audit import append_audit, list_audit
from countersign.db.connection import connect, migrate, schema_version, transaction
from countersign.db.errors import ConflictError, DataError, NotFoundError, SchemaTooNewError
from countersign.db.models import (
    ActionStatus,
    AuditEntry,
    IngestResult,
    RequestStatus,
    VendorRequest,
)
from countersign.db.requests import get_request, ingest_request, set_request_status

__all__ = [
    "ActionStatus",
    "AuditEntry",
    "ConflictError",
    "DataError",
    "IngestResult",
    "NotFoundError",
    "RequestStatus",
    "SchemaTooNewError",
    "VendorRequest",
    "append_audit",
    "connect",
    "get_request",
    "ingest_request",
    "list_audit",
    "migrate",
    "schema_version",
    "set_request_status",
    "transaction",
]
