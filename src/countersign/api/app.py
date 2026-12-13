"""The REST API (M9, ADR-0016): the workflow for other systems, as JSON.

It takes vendor requests in and reports on them; it never decides,
settles or executes an action. Countersigning happens on the dashboard,
where the reviewer is shown the exact payload first.

Each endpoint is a plain function, which FastAPI runs on a worker thread.
It opens its own connection there, authenticates the key and calls one
guarded operation, as the MCP server does. The connection is never opened
in a dependency: FastAPI may run a dependency and its endpoint on
different threads, and a SQLite connection belongs to the thread that
opened it. Checking the key on every request means a revoked key stops
working on the next one (M9-REQ-01b).

The API reads only the ``Authorization`` header, never a cookie, so a
dashboard session in the same browser grants nothing here (M9-REQ-01c).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from countersign import __version__
from countersign import operations as ops
from countersign.api.problems import BodyLimit, problem
from countersign.auth.permissions import PermissionDenied
from countersign.auth.principals import AuthenticationError, authenticate
from countersign.config import Settings, get_settings
from countersign.db import connect
from countersign.db.audit import ENTITY_TYPES
from countersign.db.errors import NotFoundError
from countersign.db.models import ActionStatus, Principal, RequestStatus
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

DEFAULT_LIMIT = 50
Limit = Annotated[int, Query(ge=1, le=200, description="At most this many")]

# The audit filter's kinds of record, as an enum so the contract lists them.
EntityType = StrEnum("EntityType", {kind.upper(): kind for kind in ENTITY_TYPES})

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


def create_api(settings: Settings | None = None) -> FastAPI:
    """The API as an ASGI app, reading the database in ``settings``. The
    dashboard mounts it at ``PREFIX``."""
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
    api.add_middleware(BodyLimit)

    @contextmanager
    def acting(
        credentials: HTTPAuthorizationCredentials | None,
    ) -> Iterator[tuple[sqlite3.Connection, Principal]]:
        if credentials is None:
            raise NotAuthenticated
        conn = connect(db_path)
        try:
            yield conn, authenticate(conn, credentials.credentials)
        finally:
            conn.close()

    @api.get("/health", tags=["service"])
    def health() -> Health:
        """Whether the database answers. Needs no key, and says nothing else
        (M9-REQ-07c)."""
        if not _answers(db_path):
            raise _Unavailable
        return Health(status="ok")

    @api.get("/monitor", tags=["monitoring"])
    def get_monitor(credentials: Credentials) -> MonitorView:
        """Requests by status, open requests by tier, and the pending queue's
        size and oldest wait: the dashboard's counts."""
        with acting(credentials) as (conn, principal):
            return MonitorView.of(ops.view_monitor(conn, principal))

    @api.get("/requests", tags=["requests"])
    def list_requests(
        credentials: Credentials, status: RequestStatus, limit: Limit = DEFAULT_LIMIT
    ) -> RequestList:
        """Vendor requests in one status, oldest first."""
        with acting(credentials) as (conn, principal):
            found = ops.view_requests(conn, principal, status=status, limit=limit)
        return RequestList(requests=[RequestSummary.of(r) for r in found])

    @api.get("/requests/{request_id}", tags=["requests"])
    def get_request(credentials: Credentials, request_id: int) -> RequestView:
        """One request: the email as received, the facts extracted from it, its
        risk assessment, and every action proposed for it."""
        with acting(credentials) as (conn, principal):
            return RequestView.of(ops.view_request(conn, principal, request_id))

    @api.get("/actions", tags=["actions"])
    def list_actions(
        credentials: Credentials, status: ActionStatus, limit: Limit = DEFAULT_LIMIT
    ) -> ActionList:
        """Proposed actions in one status, oldest first."""
        with acting(credentials) as (conn, principal):
            found = ops.view_actions(conn, principal, status=status, limit=limit)
        return ActionList(actions=[ActionSummary.of(a) for a in found])

    @api.get("/actions/{action_id}", tags=["actions"])
    def get_action(credentials: Credentials, action_id: int) -> ActionView:
        """One action in full, with the exact payload a reviewer approves or
        rejects on the dashboard."""
        with acting(credentials) as (conn, principal):
            return ActionView.of(ops.view_action(conn, principal, action_id))

    @api.get("/queue", tags=["actions"])
    def get_queue(credentials: Credentials, limit: Limit = DEFAULT_LIMIT) -> ActionList:
        """Proposals waiting for a person, oldest first."""
        with acting(credentials) as (conn, principal):
            found = ops.view_queue(conn, principal, limit=limit)
        return ActionList(actions=[ActionSummary.of(a) for a in found])

    @api.get("/audit", tags=["audit"])
    def get_audit(
        credentials: Credentials,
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
        with acting(credentials) as (conn, principal):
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
    return api


class _Unavailable(Exception):
    """The database did not answer the health check."""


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
    api.add_exception_handler(PermissionDenied, denied)
    api.add_exception_handler(NotFoundError, not_found)
    api.add_exception_handler(RequestValidationError, invalid)
    api.add_exception_handler(HTTPException, http_error)
    api.add_exception_handler(_Unavailable, unavailable)
    api.add_exception_handler(Exception, unexpected)
