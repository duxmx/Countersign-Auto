"""The data layer: SQLite with versioned writes and an append-only audit log.

See ADR-0002 (idempotent ingestion), ADR-0003 (optimistic locking) and
ADR-0004 (append-only audit log).
"""

from __future__ import annotations

from countersign.db.audit import append_audit, list_audit
from countersign.db.connection import connect, migrate, schema_version, transaction
from countersign.db.errors import DataError, SchemaTooNewError

__all__ = [
    "DataError",
    "SchemaTooNewError",
    "append_audit",
    "connect",
    "list_audit",
    "migrate",
    "schema_version",
    "transaction",
]
