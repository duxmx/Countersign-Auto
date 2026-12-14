"""Errors the data layer raises, so callers can tell the cases apart."""

from __future__ import annotations


class DataError(Exception):
    """Base class for data-layer errors."""


class SchemaTooNewError(DataError):
    """The database was migrated by newer code than this.

    Refused rather than used: this code cannot know what the newer
    migrations changed.
    """

    def __init__(self, found: int, supported: int) -> None:
        super().__init__(f"database schema version {found} is newer than supported {supported}")
        self.found = found
        self.supported = supported


class NotFoundError(DataError):
    """The row does not exist. ``entity_id`` is its ID, or the name or
    prefix it was looked up by."""

    def __init__(self, entity_type: str, entity_id: int | str) -> None:
        super().__init__(f"{entity_type} {entity_id} not found")
        self.entity_type = entity_type
        self.entity_id = entity_id


class ConflictError(DataError):
    """The row changed since the caller read it (ADR-0003).

    Carries the current version so the caller can re-read and show the
    reviewer what changed, rather than retrying blindly.
    """

    def __init__(
        self,
        entity_type: str,
        entity_id: int,
        expected_version: int,
        current_version: int,
        current_status: str | None = None,
    ) -> None:
        if current_version != expected_version:
            reason = f"is at version {current_version}, not the expected {expected_version}"
        elif current_status is not None:
            reason = f"is {current_status}, which does not allow this change"
        else:
            reason = "is in a state that does not allow this change"
        super().__init__(f"{entity_type} {entity_id} {reason}")
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.expected_version = expected_version
        self.current_version = current_version
        self.current_status = current_status


class RequestClosedError(DataError):
    """Nothing new may be proposed for a closed request (M11-REQ-04a)."""

    def __init__(self, request_id: int) -> None:
        super().__init__(f"request {request_id} is closed, so nothing new can be proposed for it")
        self.request_id = request_id


class CloseRefused(DataError):
    """A request cannot be closed by hand yet (ADR-0018): it is not in
    review, or a proposal on it is still open."""


class SelfApprovalError(DataError):
    """A principal tried to decide its own proposal (ADR-0001).

    Raised from the database's ``no_self_approval`` constraint, which holds
    even when the permission checks above it are wrong.
    """

    def __init__(self, action_id: int, principal: str) -> None:
        super().__init__(f"{principal} proposed action {action_id} and cannot also decide it")
        self.action_id = action_id
        self.principal = principal
