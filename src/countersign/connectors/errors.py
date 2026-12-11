"""Connector failures, by what the caller can do about them (M5-REQ-04).

Every error names the service and the operation. ``retryable`` tells the
caller whether trying again later could help; it never means "this module
will retry", because by the time one of these is raised the retry policy has
already run.

Messages carry what the service said about the failure, cut short, and never
a header, a request body or a credential (M5-REQ-04c).
"""

from __future__ import annotations

from typing import ClassVar

_MAX_DETAIL = 200


class ConnectorError(Exception):
    retryable: ClassVar[bool] = False

    def __init__(self, service: str, operation: str, detail: str) -> None:
        self.service = service
        self.operation = operation
        self.detail = detail[:_MAX_DETAIL]
        super().__init__(f"{service} {operation}: {self.detail}")


class ConnectorUnavailable(ConnectorError):
    """Transient failures used up the attempts. Try again later, after
    ``retry_after`` seconds when the service said."""

    retryable = True

    def __init__(
        self, service: str, operation: str, detail: str, *, retry_after: float | None = None
    ) -> None:
        super().__init__(service, operation, detail)
        self.retry_after = retry_after


class ConnectorRejected(ConnectorError):
    """The service refused the request: wrong credentials, no permission, no
    such record, invalid input. Repeating it will get the same answer."""

    def __init__(self, service: str, operation: str, detail: str, *, status: int) -> None:
        super().__init__(service, operation, f"HTTP {status}: {detail}")
        self.status = status


class OutcomeUnknown(ConnectorError):
    """A call that changes something failed in a way that does not say
    whether the change happened. Not repeated, because repeating could do it
    twice (ADR-0011): a person, or a lookup, has to find out."""


class UnexpectedResponse(ConnectorError):
    """The service answered, but not in the documented shape."""
