"""The dashboard (M8): server-rendered pages over the operations layer.

Every action is a plain HTML form and every page a plain GET; there is no
JavaScript (ADR-0014), so the content security policy refuses all script.

Each request does its database work on a worker thread with a connection
of its own, as the MCP server does: a SQLite connection belongs to the
thread that opened it, and a write waiting on the lock must not stall the
event loop.

Pages call the guarded functions in ``countersign.operations``, never the
data layer, so the dashboard can show a control the permission table would
refuse, but cannot carry it out (M8-REQ-03d).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import jinja2
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from starlette.types import ASGIApp

from countersign import operations as ops
from countersign.auth import sessions
from countersign.auth.permissions import Permission, PermissionDenied, can
from countersign.auth.principals import AuthenticationError
from countersign.auth.sessions import WebSession
from countersign.config import Settings, get_settings
from countersign.db import connect
from countersign.db.errors import ConflictError, NotFoundError
from countersign.web.security import SecurityHeaders, csrf_matches, same_origin

COOKIE = "cs_session"
HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

R = TypeVar("R")
Handler = Callable[[Request, sqlite3.Connection, WebSession, FormData | None], Response]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    href: str
    permission: Permission


NAV = (
    NavItem("queue", "Queue", "/queue", Permission.QUEUE_VIEW),
    NavItem("requests", "Requests", "/requests", Permission.QUEUE_VIEW),
    NavItem("audit", "Audit trail", "/audit", Permission.AUDIT_VIEW),
)

ERRORS = {
    403: (
        "Not allowed",
        "Your role does not allow this. If you think it should, ask an administrator.",
    ),
    404: ("Not found", "There is nothing at this address. It may have been typed wrongly."),
    405: ("Not allowed", "This address does not accept that kind of request."),
}
STALE_FORM = (
    "This form expired or did not come from this dashboard, so nothing was changed. "
    "Reload the page and try again."
)


def _environment() -> jinja2.Environment:
    """Autoescaping on for every template, whatever its name, so text from an
    email is always escaped (M8-REQ-03b). Undefined names fail loudly."""
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def create_app(settings: Settings | None = None) -> ASGIApp:
    """The dashboard as an ASGI app, reading the database in ``settings``."""
    settings = settings or get_settings()
    db_path = settings.db_path
    templates = Jinja2Templates(env=_environment())

    def render(
        request: Request,
        name: str,
        *,
        session: WebSession | None = None,
        active: str | None = None,
        status: int = 200,
        **context: Any,
    ) -> Response:
        nav = ()
        if session is not None:
            nav = tuple(item for item in NAV if can(session.principal.role, item.permission))
        return templates.TemplateResponse(
            request,
            name,
            {"session": session, "nav": nav, "active": active, **context},
            status_code=status,
        )

    def error(
        request: Request,
        status: int,
        *,
        session: WebSession | None = None,
        message: str | None = None,
    ) -> Response:
        title, default = ERRORS.get(status, ("Something went wrong", ""))
        return render(
            request,
            "error.html",
            session=session,
            status=status,
            title=title,
            message=message or default,
            code=status,
        )

    async def with_db(work: Callable[[sqlite3.Connection], R]) -> R:
        def run() -> R:
            conn = connect(db_path)
            try:
                return work(conn)
            finally:
                conn.close()

        return await run_in_threadpool(run)

    def signed_in(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        """Wrap a page: find the live session, check a POST's origin and CSRF
        token, then run ``handler`` on a worker thread. Refusals from the
        operations layer become error pages with the rail still shown."""

        async def endpoint(request: Request) -> Response:
            form = None
            if request.method == "POST":
                if not same_origin(request):
                    return error(request, 403, message=STALE_FORM)
                form = await request.form()

            def work(conn: sqlite3.Connection) -> Response:
                session = sessions.current_session(conn, request.cookies.get(COOKIE))
                if session is None:
                    return _to_sign_in()
                if form is not None and not csrf_matches(session.csrf_token, form.get("csrf")):
                    return error(request, 403, session=session, message=STALE_FORM)
                try:
                    return handler(request, conn, session, form)
                except PermissionDenied:
                    return error(request, 403, session=session)
                except NotFoundError:
                    return error(request, 404, session=session)

            return await with_db(work)

        return endpoint

    # Signing in and out ------------------------------------------------------

    async def sign_in_page(request: Request) -> Response:
        if request.method == "GET":

            def show(conn: sqlite3.Connection) -> Response:
                if sessions.current_session(conn, request.cookies.get(COOKIE)) is not None:
                    return RedirectResponse("/", status_code=303)
                return render(request, "sign_in.html", refused=False)

            return await with_db(show)

        if not same_origin(request):
            return error(request, 403, message=STALE_FORM)
        key = (await request.form()).get("key")

        def start(conn: sqlite3.Connection) -> Response:
            try:
                token, _ = sessions.sign_in(conn, key)
            except AuthenticationError:
                # One message for every cause (M8-REQ-01c, ADR-0010).
                return render(request, "sign_in.html", status=401, refused=True)
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(
                COOKIE,
                token,
                max_age=int(sessions.SESSION_TTL.total_seconds()),
                path="/",
                httponly=True,
                samesite="strict",
                # Served over plain HTTP on 127.0.0.1; HTTPS is out of scope
                # and this is a recorded gap (ADR-0015).
                secure=False,
            )
            return response

        return await with_db(start)

    def sign_out_page(
        request: Request, conn: sqlite3.Connection, session: WebSession, form: FormData | None
    ) -> Response:
        try:
            sessions.sign_out(conn, session)
        except ConflictError:
            log.info("session already ended", extra={"session_id": session.id})
        return _to_sign_in()

    # Pages ----------------------------------------------------------------

    def home(
        request: Request, conn: sqlite3.Connection, session: WebSession, form: FormData | None
    ) -> Response:
        first = next((i for i in NAV if can(session.principal.role, i.permission)), None)
        if first is None:
            return error(request, 403, session=session)
        return RedirectResponse(first.href, status_code=303)

    def queue_page(
        request: Request, conn: sqlite3.Connection, session: WebSession, form: FormData | None
    ) -> Response:
        pending = ops.view_queue(conn, session.principal)
        return render(request, "queue.html", session=session, active="queue", pending=pending)

    # Errors raised outside a signed-in page: unknown routes, wrong methods
    # and anything unexpected. The last is logged by the server and shown
    # without detail.

    async def http_error(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        return error(request, status)

    async def server_error(request: Request, exc: Exception) -> Response:
        return error(
            request,
            500,
            message="The dashboard hit an error it did not expect. It has been logged.",
        )

    app = Starlette(
        routes=[
            Route("/sign-in", sign_in_page, methods=["GET", "POST"]),
            Route("/sign-out", signed_in(sign_out_page), methods=["POST"]),
            Route("/", signed_in(home), methods=["GET"]),
            Route("/queue", signed_in(queue_page), methods=["GET"]),
            Mount("/static", StaticFiles(directory=STATIC), name="static"),
        ],
        exception_handlers={HTTPException: http_error, Exception: server_error},
    )
    return SecurityHeaders(app)


def _to_sign_in() -> Response:
    """Back to the sign-in page, clearing a cookie that no longer works."""
    response = RedirectResponse("/sign-in", status_code=303)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return response
