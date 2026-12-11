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
    """The row to update does not exist."""

    def __init__(self, entity_type: str, entity_id: int) -> None:
        super().__init__(f"{entity_type} {entity_id} not found")
        self.entity_type = entity_type
        self.entity_id = entity_id


class ConflictError(DataError):
    """The row changed since the caller read it (ADR-0003).

    Carries the current version so the caller can re-read and show the
    reviewer what changed, rather than retrying blindly.
    """

    def __init__(
        self, entity_type: str, entity_id: int, expected_version: int, current_version: int
    ) -> None:
        super().__init__(
            f"{entity_type} {entity_id} was at version {current_version}, "
            f"not the expected {expected_version}"
        )
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.expected_version = expected_version
        self.current_version = current_version
