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
