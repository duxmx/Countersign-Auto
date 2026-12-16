"""Row types returned by the data layer.

Frozen dataclasses rather than pydantic models: rows come from our own
database, not across a trust boundary, so there is nothing to validate.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class RequestStatus(StrEnum):
    RECEIVED = "received"
    IN_REVIEW = "in_review"
    CLOSED = "closed"


class ActionStatus(StrEnum):
    """The lifecycle of ADR-0012; the database allows only its transitions."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    # Claimed by an executor, which is calling the other system now.
    EXECUTING = "executing"
    EXECUTED = "executed"
    # The other system refused, or the stored payload no longer validates.
    FAILED = "failed"
    # It may or may not have happened; a person has to find out.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class AuditEntry:
    id: int
    occurred_at: str
    actor: str
    action: str
    entity_type: str
    entity_id: int
    detail: dict[str, Any]

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> AuditEntry:
        return cls(
            id=row["id"],
            occurred_at=row["occurred_at"],
            actor=row["actor"],
            action=row["action"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            detail=json.loads(row["detail"]),
        )


@dataclass(frozen=True)
class VendorRequest:
    id: int
    source_message_id: str
    sender: str
    subject: str
    body: str
    received_at: str
    status: RequestStatus
    version: int
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> VendorRequest:
        values = dict(row)
        values["status"] = RequestStatus(values["status"])
        return cls(**values)


@dataclass(frozen=True)
class IngestResult:
    """What ``ingest_request`` did: the stored request, and whether it is new."""

    request: VendorRequest
    created: bool


@dataclass(frozen=True)
class ProposedAction:
    id: int
    request_id: int
    kind: str
    payload: dict[str, Any]
    status: ActionStatus
    proposed_by: str
    decided_by: str | None
    decided_at: str | None
    decision_note: str | None
    version: int
    created_at: str
    updated_at: str
    claimed_by: str | None = None
    claimed_at: str | None = None
    executed_at: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    outcome_detail: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> ProposedAction:
        values = dict(row)
        values["status"] = ActionStatus(values["status"])
        values["payload"] = json.loads(values["payload"])
        values["result"] = json.loads(values["result"])
        return cls(**values)


@dataclass(frozen=True)
class Principal:
    """A person or agent that can act (ADR-0010). ``role`` is a plain string
    here; ``countersign.auth.permissions.Role`` gives it meaning."""

    id: int
    name: str
    role: str
    active: bool
    version: int
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Principal:
        values = dict(row)
        values["active"] = bool(values["active"])
        return cls(**values)


@dataclass(frozen=True)
class ApiKey:
    """A stored key: its prefix and hash, never the key itself."""

    id: int
    principal_id: int
    prefix: str
    key_hash: str = field(repr=False)
    revoked_at: str | None
    version: int
    created_at: str
    updated_at: str
    # Fixed when the key is issued (ADR-0022); the schema refuses a change.
    expires_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> ApiKey:
        return cls(**dict(row))

    def expired(self, at: str) -> bool:
        """Whether the key's lifetime is over at ``at``, a stored UTC timestamp."""
        return self.expires_at <= at

    def working(self, at: str) -> bool:
        """Not revoked and not expired: the one definition the listing, the
        lockout rule and recovery share."""
        return self.revoked_at is None and not self.expired(at)


@dataclass(frozen=True)
class IssuedKey:
    """A key at the moment of issue: the only time the raw key exists.

    ``raw_key`` is left out of ``repr`` so the key cannot leak into a log
    line or a test failure message by accident.
    """

    principal: Principal
    key: ApiKey
    raw_key: str = field(repr=False)
