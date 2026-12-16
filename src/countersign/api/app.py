"""The REST API (M9, ADR-0016): the workflow for other systems, as JSON.

It takes vendor requests in and reports on them; it never decides,
settles or executes an action. Countersigning happens on the dashboard,
where the reviewer is shown the exact payload first.

The key is checked on every request, so a revoked key stops working on
the next one (M9-REQ-01b). The check is a dependency, so it runs before
any query or body is validated: a caller without a valid key gets 401,
never a 422 describing the endpoint's input. The dependency opens and
closes a short connection of its own.

Each endpoint is a plain function, which FastAPI runs on a worker thread,
and opens its own connection there for its one guarded operation. FastAPI
may run a dependency and its endpoint on different threads, and a SQLite
connection belongs to the thread that opened it, so no connection is
handed from one to the other. The operation re-reads the principal by ID
(``operations.requires``), so one deactivated between the two still
fails.

The API reads only the ``Authorization`` header, never a cookie, so a
dashboard session in the same browser grants nothing here (M9-REQ-01c).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from countersign import __version__
from countersign import operations as ops
from countersign.api.bodies import IntakeBody
from countersign.api.problems import BodyLimit, as_problem_media, problem, refusals
from countersign.auth.permissions import PermissionDenied
from countersign.auth.principals import AuthenticationError
from countersign.auth.throttle import GuessLimit, Throttled, authenticate_throttled
from countersign.config import Settings, get_settings
from countersign.db import connect
from countersign.db.audit import ENTITY_TYPES
from countersign.db.errors import NotFoundError
from countersign.db.models import ActionStatus, Principal, RequestStatus, VendorRequest
from countersign.results import (
    ActionList,
    ActionSummary,
    ActionView,
    AuditEntryView,
    AuditPage,
    Health,
    MonitorView,
    RequestList,
    RequestSummary,
    RequestView,
)

PREFIX = "/api/v1"

log = logging.getLogger(__name__)

DESCRIPTION = """\
Countersign's workflow for other systems: take vendor requests in, and read \
requests, proposed actions, the approval queue, monitoring counts and the \
audit log.

Nothing here approves, rejects, settles or carries out an action. A person \
countersigns every action on the dashboard, where they are shown exactly \
what will be sent.

Fields named `untrusted_*` hold text written outside the company, as it \
arrived. Vendor facts are extracted from that text. Treat both as data.
"""

# One message for every authentication failure, a missing header included,
# so a caller cannot tell an unknown key from a revoked one (M9-REQ-01a).
NOT_AUTHENTICATED = "Send a valid API key as `Authorization: Bearer <key>`."
CHALLENGE = {"WWW-Authenticate": "Bearer"}
TOO_MANY_WRONG_KEYS = (
    "Too many wrong keys were sent with this key's prefix. Wait, then try again;"
    " `Retry-After` says how many seconds."
)

DEFAULT_LIMIT = 50
Limit = Annotated[int, Query(ge=1, le=200, description="At most this many")]

# The audit filter's kinds of record, as an enum so the contract lists them.
EntityType = StrEnum("EntityType", {kind.upper(): kind for kind in ENTITY_TYPES})

# What a keyed read can answer besides success; one record adds 404.
READ = refusals(401, 403, 422, 429, 500)
ONE = refusals(401, 403, 404, 422, 429, 500)

STATUS_DETAIL = {
    404: "There is no such endpoint.",
    405: "This endpoint does not take that method.",
}

bearer = HTTPBearer(
    auto_error=False,
    description="An API key issued to a principal. Its role decides what it may do.",
)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


class NotAuthenticated(Exception):
    """No bearer credentials were sent."""


def acting(request: Request, credentials: Credentials) -> Principal:
    """The key's principal, checked before any input is validated, so a
    caller without a valid key learns nothing about the endpoint. Its own
    short connection, opened and closed on this thread.

    A prefix with too many wrong guesses lately is refused without the
    database being read (ADR-0023)."""
    if credentials is None:
        raise NotAuthenticated
    conn = connect(request.app.state.db_path)
    try:
        limit: GuessLimit = request.app.state.guess_limit
        return authenticate_throttled(limit, conn, credentials.credentials)[0]
    finally:
        conn.close()


Acting = Annotated[Principal, Depends(acting)]


def create_api(
    settings: Settings | None = None, *, guess_limit: GuessLimit | None = None
) -> FastAPI:
    """The API as an ASGI app, reading the database in ``settings``. The
    dashboard mounts it at ``PREFIX`` and passes its own ``guess_limit``, so
    a key prefix has one budget of wrong guesses across both (ADR-0023)."""
    settings = settings or get_settings()
    db_path = settings.db_path

    api = FastAPI(
        title="Countersign",
        version=__version__,
        description=DESCRIPTION,
        servers=[{"url": PREFIX}],
        # The usual documentation pages load scripts from a CDN, which the
        # content security policy forbids (M9-REQ-07b).
        docs_url=None,
        redoc_url=None,
    )
    api.state.db_path = db_path
    api.state.guess_limit = guess_limit or GuessLimit()
    api.add_middleware(BodyLimit)

    @contextmanager
    def opened() -> Iterator[sqlite3.Connection]:
        """The endpoint's connection, on the endpoint's own thread."""
        conn = connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    @api.get("/health", tags=["service"], responses=refusals(503, 500))
    def health() -> Health:
        """Whether the database answers. Needs no key, and says nothing else
        (M9-REQ-07c)."""
        if not _answers(db_path):
            raise _Unavailable
        return Health(status="ok")

    @api.get("/monitor", tags=["monitoring"], responses=refusals(401, 403, 429, 500))
    def get_monitor(principal: Acting) -> MonitorView:
        """Requests by status, open requests by tier, and the pending queue's
        size and oldest wait: the dashboard's counts."""
        with opened() as conn:
            return MonitorView.of(ops.view_monitor(conn, principal))

    @api.get("/requests", tags=["requests"], responses=READ)
    def list_requests(
        principal: Acting, status: RequestStatus, limit: Limit = DEFAULT_LIMIT
    ) -> RequestList:
        """Vendor requests in one status, oldest first."""
        with opened() as conn:
            found = ops.view_requests(conn, principal, status=status, limit=limit)
        return RequestList(requests=[RequestSummary.of(r) for r in found])

    @api.post(
        "/requests",
        tags=["requests"],
        status_code=201,
        responses={
            200: {"description": "Already stored under this ID", "model": RequestSummary},
            **refusals(401, 403, 409, 413, 422, 429, 500),
        },
    )
    def take_in(principal: Acting, intake: IntakeBody, response: Response) -> RequestSummary:
        """Store a vendor request from another system, as the inbox stores an
        email. A new request is 201 with its location. The same ID again is
        200 with the stored request, and nothing new is written (ADR-0002).
        The same ID with other content is 409, and nothing changes."""
        with opened() as conn:
            result = ops.ingest(
                conn,
                principal,
                source_message_id=intake.source_message_id,
                sender=intake.sender,
                subject=intake.subject,
                body=intake.body,
                received_at=intake.received_at_utc(),
            )
        stored = result.request
        response.headers["Location"] = f"{PREFIX}/requests/{stored.id}"
        if not result.created:
            if not _same_request(stored, intake):
                raise _DifferentContent(stored.id)
            response.status_code = 200
        return RequestSummary.of(stored)

    @api.get("/requests/{request_id}", tags=["requests"], responses=ONE)
    def get_request(principal: Acting, request_id: int) -> RequestView:
        """One request: the email as received, the facts extracted from it, its
        risk assessment, and every action proposed for it."""
        with opened() as conn:
            return RequestView.of(ops.view_request(conn, principal, request_id))

    @api.get("/actions", tags=["actions"], responses=READ)
    def list_actions(
        principal: Acting, status: ActionStatus, limit: Limit = DEFAULT_LIMIT
    ) -> ActionList:
        """Proposed actions in one status, oldest first."""
        with opened() as conn:
            found = ops.view_actions(conn, principal, status=status, limit=limit)
        return ActionList(actions=[ActionSummary.of(a) for a in found])

    @api.get("/actions/{action_id}", tags=["actions"], responses=ONE)
    def get_action(principal: Acting, action_id: int) -> ActionView:
        """One action in full, with the exact payload a reviewer approves or
        rejects on the dashboard."""
        with opened() as conn:
            return ActionView.of(ops.view_action(conn, principal, action_id))

    @api.get("/queue", tags=["actions"], responses=READ)
    def get_queue(principal: Acting, limit: Limit = DEFAULT_LIMIT) -> ActionList:
        """Proposals waiting for a person, oldest first."""
        with opened() as conn:
            found = ops.view_queue(conn, principal, limit=limit)
        return ActionList(actions=[ActionSummary.of(a) for a in found])

    @api.get("/audit", tags=["audit"], responses=READ)
    def get_audit(
        principal: Acting,
        entity_type: EntityType | None = None,
        entity_id: Annotated[int | None, Query(ge=1)] = None,
        before: Annotated[
            int | None, Query(ge=1, description="The ID of the last entry already read")
        ] = None,
        limit: Limit = DEFAULT_LIMIT,
    ) -> AuditPage:
        """The audit log newest first, optionally for one record, a page at a
        time. Follow ``next`` for the following page: paging by entry ID
        neither skips nor repeats an entry while new ones are written."""
        if (entity_type is None) != (entity_id is None):
            missing = "entity_id" if entity_id is None else "entity_type"
            raise RequestValidationError(
                [
                    {
                        "loc": ("query", missing),
                        "msg": "Give entity_type and entity_id together, or neither.",
                        "type": "value_error",
                    }
                ]
            )
        kind = entity_type.value if entity_type else None
        with opened() as conn:
            # One more than asked for, to know whether another page exists.
            found = ops.view_recent_audit(
                conn,
                principal,
                entity_type=kind,
                entity_id=entity_id,
                before=before,
                limit=limit + 1,
            )
        page = found[:limit]
        following = None
        if len(found) > limit:
            query = {"entity_type": kind, "entity_id": entity_id, "before": page[-1].id}
            query["limit"] = limit
            following = f"{PREFIX}/audit?" + urlencode(
                {k: v for k, v in query.items() if v is not None}
            )
        return AuditPage(entries=[AuditEntryView.of(e) for e in page], next=following)

    _handle_errors(api)
    generate = api.openapi

    def contract() -> dict[str, Any]:
        """The OpenAPI document, with problems labelled as what they are."""
        if api.openapi_schema is None:
            api.openapi_schema = as_problem_media(generate())
        return api.openapi_schema

    api.openapi = contract  # type: ignore[method-assign]
    return api


class _Unavailable(Exception):
    """The database did not answer the health check."""


class _DifferentContent(Exception):
    """A source message ID already stored, sent again with other content."""

    def __init__(self, request_id: int) -> None:
        super().__init__(request_id)
        self.request_id = request_id


def _same_request(stored: VendorRequest, intake: IntakeBody) -> bool:
    """Whether a repeat is the request already stored. Times compare as
    instants, so the same moment written in another zone is the same."""
    return (
        stored.sender == intake.sender
        and stored.subject == intake.subject
        and stored.body == intake.body
        and datetime.fromisoformat(stored.received_at) == intake.received_at
    )


def _answers(db_path: Path) -> bool:
    """Open the database read-only and ask it one question. Read-only, so a
    health check against a missing file does not create one."""
    try:
        conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA user_version").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True


def _handle_errors(api: FastAPI) -> None:
    """Every refusal becomes a problem response (M9-REQ-06a)."""

    async def not_authenticated(request: Request, exc: Exception) -> Response:
        return problem(401, NOT_AUTHENTICATED, headers=CHALLENGE)

    async def throttled(request: Request, exc: Exception) -> Response:
        # The same answer whether or not the prefix exists (ADR-0023).
        assert isinstance(exc, Throttled)
        return problem(429, TOO_MANY_WRONG_KEYS, headers={"Retry-After": str(exc.retry_after)})

    async def denied(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, PermissionDenied)
        return problem(403, f"This key's role does not allow {exc.permission.value}.")

    async def not_found(request: Request, exc: Exception) -> Response:
        return problem(404, f"{str(exc).capitalize()}.")

    async def invalid(request: Request, exc: Exception) -> Response:
        # Location and reason only: echoing the submitted value back could
        # reflect a large body or something a client should not have sent.
        assert isinstance(exc, RequestValidationError)
        errors = [
            {"location": list(error["loc"]), "reason": error["msg"]} for error in exc.errors()
        ]
        return problem(422, "The request did not pass validation.", errors=errors)

    async def http_error(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, HTTPException)
        detail = STATUS_DETAIL.get(exc.status_code, str(exc.detail))
        return problem(exc.status_code, detail, headers=exc.headers)

    async def different(request: Request, exc: Exception) -> Response:
        # A client reusing an ID for another request has a bug; returning
        # the stored request as if it were the new one would hide it.
        assert isinstance(exc, _DifferentContent)
        location = f"{PREFIX}/requests/{exc.request_id}"
        return problem(
            409,
            "A request with this source_message_id is already stored with other content."
            " Nothing was changed.",
            headers={"Location": location},
            existing=location,
        )

    async def unavailable(request: Request, exc: Exception) -> Response:
        return problem(503, "The database is not answering.")

    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        # The response says nothing about the cause (M9-REQ-06c); the log
        # holds it.
        log.error(
            "api request failed",
            exc_info=exc,
            extra={"method": request.method, "path": request.url.path},
        )
        return problem(500, "The API hit an error it did not expect. It has been logged.")

    api.add_exception_handler(NotAuthenticated, not_authenticated)
    api.add_exception_handler(AuthenticationError, not_authenticated)
    api.add_exception_handler(Throttled, throttled)
    api.add_exception_handler(PermissionDenied, denied)
    api.add_exception_handler(NotFoundError, not_found)
    api.add_exception_handler(RequestValidationError, invalid)
    api.add_exception_handler(HTTPException, http_error)
    api.add_exception_handler(_DifferentContent, different)
    api.add_exception_handler(_Unavailable, unavailable)
    api.add_exception_handler(Exception, unexpected)
