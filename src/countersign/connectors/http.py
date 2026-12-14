"""The one place a live connector sends an HTTP request (M5-REQ-03f).

``HttpService.call`` applies ADR-0011: whether a failure is retried depends
on whether the call changes something. Every call must say, through the
required ``changes_state`` argument, so a call that forgets fails at once
instead of quietly getting the read rule.

| Failure                                         | Read   | Change           |
|-------------------------------------------------|--------|------------------|
| connection never opened, or no pooled slot      | retry  | retry            |
| 429, 503 (the service did not act)              | retry  | retry            |
| timeout or broken connection after sending, 5xx | retry  | ``OutcomeUnknown`` |
| other 4xx                                       | ``ConnectorRejected`` | same |

Only this module imports the HTTP library, and a test enforces that, so a
connector cannot send a request around the policy.

Logging: one line per attempt with the service, operation, attempt, status,
outcome and duration. Never the URL (its path can name a mailbox and its
query can hold anything), never headers, never a body (M5-REQ-05b).
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import httpx2
from pydantic import BaseModel, ValidationError

from countersign.connectors.errors import (
    ConnectorRejected,
    ConnectorUnavailable,
    OutcomeUnknown,
    UnexpectedResponse,
)
from countersign.retry import RetriesExhausted, RetryPolicy, TransientFailure, retry_call

log = logging.getLogger(__name__)

M = TypeVar("M", bound=BaseModel)

# The service did not act on the request: safe to repeat even a change.
NOT_ACTED_ON = frozenset({429, 503})

# Re-exported so other modules can name the type without importing the
# HTTP library, which only this module may do.
Transport = httpx2.BaseTransport

DEFAULT_TIMEOUT = httpx2.Timeout(15.0, connect=5.0)
USER_AGENT = "countersign"


def make_client(
    *,
    base_url: str = "",
    auth: tuple[str, str] | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> httpx2.Client:
    """An HTTP client with the settings every connector needs.

    ``trust_env=False``: the library would otherwise pick up proxy settings
    and ``.netrc`` credentials from the environment, which would let
    variables outside ``CREDENTIAL_ENV_VARS`` change what a connector does
    (ADR-0006). Redirects are not followed, so a credential is never sent on
    to a host it was not meant for. ``transport`` is for tests only.
    """
    return httpx2.Client(
        base_url=base_url,
        auth=httpx2.BasicAuth(*auth) if auth else None,
        transport=transport,
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Seconds to wait from a ``Retry-After`` header, either form; None if
    absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


def error_detail(response: httpx2.Response) -> str:
    """What the service said went wrong, from the error shapes ServiceNow,
    Graph and the Microsoft identity platform use; the reason phrase
    otherwise. Never the raw body."""
    try:
        payload = response.json()
    except (ValueError, UnicodeDecodeError):
        return response.reason_phrase or "no detail"
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping) and isinstance(error.get("message"), str):
            # ServiceNow puts the reason in ``detail``: its message for a
            # refused write is only "Operation Failed".
            detail = error.get("detail")
            if isinstance(detail, str) and detail.strip():
                return f"{error['message']}: {' '.join(detail.split())}"
            return error["message"]
        if isinstance(error, str):
            description = payload.get("error_description")
            return description if isinstance(description, str) else error
    return response.reason_phrase or "no detail"


class HttpService:
    """One service's HTTP calls, each under the retry rule of ADR-0011."""

    def __init__(
        self,
        service: str,
        client: httpx2.Client,
        policy: RetryPolicy | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self.service = service
        self._client = client
        self._policy = policy or RetryPolicy()
        self._sleep = sleep
        self._rand = rand

    def call(
        self,
        operation: str,
        method: str,
        url: str,
        *,
        changes_state: bool,
        json: Any = None,
        data: Mapping[str, str] | None = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx2.Response:
        """Send one logical request, retrying where ADR-0011 allows, and
        return the 2xx response."""

        def attempt(n: int) -> httpx2.Response:
            started = time.perf_counter()
            status: int | None = None
            outcome = "error"
            try:
                try:
                    response = self._client.request(
                        method, url, json=json, data=data, params=params, headers=headers
                    )
                except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout) as exc:
                    # The request never left: safe to repeat even a change.
                    outcome = "retry"
                    raise TransientFailure(f"could not connect ({type(exc).__name__})") from exc
                except httpx2.TransportError as exc:
                    # Sent, then lost: the service may have acted.
                    if changes_state:
                        outcome = "unknown"
                        raise OutcomeUnknown(
                            self.service,
                            operation,
                            f"no answer after sending ({type(exc).__name__})",
                        ) from exc
                    outcome = "retry"
                    raise TransientFailure(f"no answer ({type(exc).__name__})") from exc

                status = response.status_code
                if 200 <= status < 300:
                    outcome = "ok"
                    return response
                if status in NOT_ACTED_ON:
                    outcome = "retry"
                    raise TransientFailure(
                        f"HTTP {status}",
                        retry_after=parse_retry_after(response.headers.get("Retry-After")),
                    )
                if status >= 500:
                    if changes_state:
                        outcome = "unknown"
                        raise OutcomeUnknown(self.service, operation, f"HTTP {status}")
                    outcome = "retry"
                    raise TransientFailure(f"HTTP {status}")
                if 400 <= status < 500:
                    outcome = "rejected"
                    raise ConnectorRejected(
                        self.service, operation, error_detail(response), status=status
                    )
                outcome = "unexpected"
                raise UnexpectedResponse(self.service, operation, f"HTTP {status}")
            finally:
                log.info(
                    "external call",
                    extra={
                        "service": self.service,
                        "operation": operation,
                        "method": method,
                        "attempt": n,
                        "status": status,
                        "outcome": outcome,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )

        try:
            return retry_call(attempt, self._policy, sleep=self._sleep, rand=self._rand)
        except RetriesExhausted as exc:
            raise ConnectorUnavailable(
                self.service, operation, str(exc), retry_after=exc.retry_after
            ) from exc

    def json(self, response: httpx2.Response, operation: str) -> Any:
        """The response body as JSON, or ``UnexpectedResponse``."""
        try:
            return response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise UnexpectedResponse(self.service, operation, "body is not JSON") from exc

    def parse(self, model: type[M], payload: Any, operation: str) -> M:
        """``payload`` validated as ``model``, or ``UnexpectedResponse``
        naming the first field that did not fit (M5-REQ-04b)."""
        try:
            return model.model_validate(payload)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"]) or "body"
            raise UnexpectedResponse(self.service, operation, f"{where}: {first['msg']}") from exc
