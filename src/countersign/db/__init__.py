"""The data layer: SQLite with versioned writes and an append-only audit log.

See ADR-0002 (idempotent ingestion), ADR-0003 (optimistic locking) and
ADR-0004 (append-only audit log).
"""

from __future__ import annotations

from countersign.db.actions import (
    decide_action,
    get_action,
    list_pending_actions,
    mark_executed,
    propose_action,
)
from countersign.db.audit import append_audit, list_audit
from countersign.db.connection import connect, migrate, schema_version, transaction
from countersign.db.errors import (
    ConflictError,
    DataError,
    NotFoundError,
    SchemaTooNewError,
    SelfApprovalError,
)
from countersign.db.models import (
    ActionStatus,
    AuditEntry,
    IngestResult,
    Principal,
    ProposedAction,
    RequestStatus,
    VendorRequest,
)
from countersign.db.requests import (
    get_request,
    ingest_request,
    latest_received_at,
    set_request_status,
)

__all__ = [
    "ActionStatus",
    "AuditEntry",
    "ConflictError",
    "DataError",
    "IngestResult",
    "NotFoundError",
    "Principal",
    "ProposedAction",
    "RequestStatus",
    "SchemaTooNewError",
    "SelfApprovalError",
    "VendorRequest",
    "append_audit",
    "connect",
    "decide_action",
    "get_action",
    "get_request",
    "ingest_request",
    "latest_received_at",
    "list_audit",
    "list_pending_actions",
    "mark_executed",
    "migrate",
    "propose_action",
    "schema_version",
    "set_request_status",
    "transaction",
]
