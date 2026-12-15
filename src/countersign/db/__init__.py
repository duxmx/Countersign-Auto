"""The data layer: SQLite with versioned writes and an append-only audit log.

See ADR-0002 (idempotent ingestion), ADR-0003 (optimistic locking) and
ADR-0004 (append-only audit log).
"""

from __future__ import annotations

from countersign.db.actions import (
    Outcome,
    actions_for_request,
    claim_action,
    decide_action,
    expire_claims,
    finish_action,
    get_action,
    list_actions,
    list_pending_actions,
    propose_action,
    resolve_action,
)
from countersign.db.audit import append_audit, list_audit
from countersign.db.connection import connect, migrate, schema_version, transaction
from countersign.db.errors import (
    ConflictError,
    DataError,
    NotFoundError,
    RequestClosedError,
    SchemaTooNewError,
    SelfApprovalError,
)
from countersign.db.installation import ticket_key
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
    list_requests,
    set_request_status,
)

__all__ = [
    "ActionStatus",
    "AuditEntry",
    "ConflictError",
    "DataError",
    "IngestResult",
    "NotFoundError",
    "Outcome",
    "Principal",
    "ProposedAction",
    "RequestClosedError",
    "RequestStatus",
    "SchemaTooNewError",
    "SelfApprovalError",
    "VendorRequest",
    "actions_for_request",
    "append_audit",
    "claim_action",
    "connect",
    "decide_action",
    "expire_claims",
    "finish_action",
    "get_action",
    "get_request",
    "ingest_request",
    "latest_received_at",
    "list_actions",
    "list_audit",
    "list_pending_actions",
    "list_requests",
    "migrate",
    "propose_action",
    "resolve_action",
    "schema_version",
    "set_request_status",
    "ticket_key",
    "transaction",
]
