"""The dashboard (M8): server-rendered pages over the operations layer.

Every action is a plain HTML form and every page a plain GET; there is no
JavaScript (ADR-0014), so the content security policy refuses all script.

Each request does its database work on a worker thread with a connection
of its own, as the MCP server does: a SQLite connection belongs to the
thread that opened it, and a write waiting on the lock must not stall the
event loop.

Pages call the guarded functions in ``countersign.operations``, never the
data layer. Hiding a control from a role is a courtesy; the permission
table is what refuses a forged form (M8-REQ-03d).

Signing in takes one of two forms (ADR-0020). With single sign-on
configured, people sign in with Microsoft and only with Microsoft; a key
pasted into the old form is refused, whoever it belongs to. Without it,
people sign in with a key, and the page says this is the demo mode.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlencode, urlsplit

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
from countersign.api import PREFIX as API_PREFIX
from countersign.api import create_api
from countersign.auth import identities, sessions
from countersign.auth.oidc import (
    Provider,
    SignInFailed,
    TokenRefused,
    build_provider,
    oidc_config,
)
from countersign.auth.permissions import Permission, PermissionDenied, can
from countersign.auth.principals import AuthenticationError
from countersign.auth.sessions import WebSession
from countersign.auth.throttle import GuessLimit, Throttled
from countersign.config import Settings, get_settings
from countersign.db import connect
from countersign.db.errors import CloseRefused, ConflictError, NotFoundError, SelfApprovalError
from countersign.db.models import ActionStatus, Principal, ProposedAction, RequestStatus
from countersign.risk import wording
from countersign.risk.policy import TIER_THRESHOLDS, Tier
from countersign.web import views
from countersign.web.security import RequestGuard, SecurityHeaders, csrf_matches, same_origin

COOKIE = "cs_session"
# Names one trip to Microsoft and back. SameSite=Lax, unlike the session
# cookie, because Microsoft sends the browser back with a top-level GET from
# its own site, which a Strict cookie would not accompany. It grants
# nothing: the attempt it names works once and ends after ten minutes.
ATTEMPT_COOKIE = "cs_sign_in"
ATTEMPT_PATH = "/sign-in"
CALLBACK_PATH = "/sign-in/callback"
DEFAULT_ORIGIN = "http://localhost:8000"
HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

# A decision note is a sentence or two for the record, not a document.
NOTE_MAX = 2000
QUEUE_LIMIT = 200
LIST_LIMIT = 200
AUDIT_PAGE = 100
NOT_ASSESSED = "NOT ASSESSED"

R = TypeVar("R")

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
    400: (
        "Form not understood",
        "The form arrived incomplete, so nothing was changed. Reload the page and try again.",
    ),
    403: (
        "Not allowed",
        "Your role does not allow this. If you think it should, ask an administrator.",
    ),
    404: ("Not found", "There is nothing at this address. It may have been typed wrongly."),
    405: ("Not allowed", "This address does not accept that kind of request."),
    413: ("Form too large", "That form was too large to be one of ours, so nothing was changed."),
}
STALE_FORM = (
    "This form expired or did not come from this dashboard, so nothing was changed. "
    "Reload the page and try again."
)
CHANGED_FIRST = (
    "Someone changed this proposal after you opened it, so your {what} was not applied. "
    "It is shown below as it stands now."
)
REQUEST_CHANGED_FIRST = (
    "Someone changed this request after you opened it, so it was not closed. "
    "It is shown below as it stands now."
)
# What a person reads when a Microsoft sign-in does not end in a session.
# The log says which check failed; the page never does (M13-REQ-03d).
SIGN_IN_PROBLEMS = {
    "expired": "That sign-in expired or was already used. Start again.",
    "cancelled": "Microsoft did not sign you in. Start again when you are ready.",
    "unavailable": "Microsoft could not complete the sign-in. Try again in a moment.",
    "unverified": "Your sign-in could not be verified, so it was not accepted. Start again.",
    "no access": "Your Microsoft account is not allowed in. Ask an administrator.",
    "too many": "That code did not work five times. Sign in again to try once more.",
    "keys": (
        "People sign in with Microsoft here. API keys are for software, such as the agent,"
        " and cannot open the dashboard."
    ),
}
WRONG_CODE = "That code did not work. Check it with whoever gave it to you, and try again."
OWN_PROPOSAL = (
    "You proposed this action, so you cannot decide it. Someone else has to countersign it."
)


@dataclass(frozen=True)
class Visit:
    """One signed-in request: who is asking, over which connection."""

    request: Request
    conn: sqlite3.Connection
    session: WebSession
    form: FormData | None

    @property
    def principal(self) -> Principal:
        return self.session.principal

    def may(self, permission: Permission) -> bool:
        return can(self.principal.role, permission)


Handler = Callable[[Visit], Response]


def _environment() -> jinja2.Environment:
    """Autoescaping on for every template, whatever its name, so text from an
    email is always escaped (M8-REQ-03b). Undefined names fail loudly."""
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["when"] = views.when
    env.globals["synthetic"] = views.is_synthetic
    return env


def _int(value: object) -> int | None:
    if isinstance(value, str) and value.isdigit() and len(value) < 10:
        return int(value)
    return None


def _note(form: FormData) -> tuple[bool, str | None]:
    """A form's optional note: (acceptable, note or None)."""
    raw = form.get("note")
    if raw is None:
        return True, None
    if not isinstance(raw, str) or len(raw) > NOTE_MAX:
        return False, None
    return True, raw.strip() or None


def _case(detail: ops.RequestDetail) -> dict[str, Any]:
    """What the case report shows of a request, on any page that shows it."""
    facts = detail.extraction.facts if detail.extraction else None
    assessment = detail.assessment.assessment if detail.assessment else None
    return {
        "vendor_request": detail.request,
        "request_ref": views.request_ref(detail.request),
        "vendor": views.vendor_of(facts),
        "facts": views.facts_of(facts) if facts else None,
        "assessment": assessment,
        "signals": views.signals_of(assessment) if assessment else (),
        "floors": wording.floors_of(assessment) if assessment else (),
        "thresholds": {t.value: points for t, points in TIER_THRESHOLDS.items()},
    }


def create_app(
    settings: Settings | None = None,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    provider: Provider | None = None,
    origin: str = DEFAULT_ORIGIN,
    allowed_hosts: Collection[str] | None = None,
    guess_limit: GuessLimit | None = None,
) -> ASGIApp:
    """The dashboard as an ASGI app, reading the database in ``settings``.

    With single sign-on configured, ``origin`` is where people open the
    dashboard: Microsoft sends them back to its callback, so it must match
    the app registration's redirect URI exactly. ``provider`` is for tests.
    ``allowed_hosts`` are the ``Host`` values the dashboard answers to;
    ``countersign web`` passes its own two, and None checks nothing.
    ``guess_limit`` counts wrong guesses at a key, for the dashboard and
    the API together (ADR-0023); tests pass one with a clock they control.
    Raises ``ConfigurationError`` if single sign-on is only partly set up.
    """
    settings = settings or get_settings()
    db_path = settings.db_path
    guess_limit = guess_limit or GuessLimit()
    templates = Jinja2Templates(env=_environment())
    sso = oidc_config(settings)
    if sso is not None and provider is None:
        provider = build_provider(sso)
    microsoft = provider if sso is not None else None
    redirect_uri = f"{origin}{CALLBACK_PATH}"

    def render(
        request: Request,
        name: str,
        *,
        visit: Visit | None = None,
        active: str | None = None,
        status: int = 200,
        **context: Any,
    ) -> Response:
        nav: tuple[NavItem, ...] = ()
        queue_count = None
        if visit is not None:
            nav = tuple(item for item in NAV if visit.may(item.permission))
            if visit.may(Permission.QUEUE_VIEW):
                queue_count = ops.view_monitor(visit.conn, visit.principal).pending_actions
        return templates.TemplateResponse(
            request,
            name,
            {
                "session": visit.session if visit else None,
                "nav": nav,
                "active": active,
                "queue_count": queue_count,
                **context,
            },
            status_code=status,
        )

    def error(
        request: Request,
        status: int,
        *,
        visit: Visit | None = None,
        message: str | None = None,
    ) -> Response:
        title, default = ERRORS.get(status, ("Something went wrong", ""))
        return render(
            request,
            "error.html",
            visit=visit,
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
                visit = Visit(request, conn, session, form)
                if form is not None and not csrf_matches(session.csrf_token, form.get("csrf")):
                    return error(request, 403, visit=visit, message=STALE_FORM)
                try:
                    return handler(visit)
                except PermissionDenied:
                    return error(request, 403, visit=visit)
                except NotFoundError:
                    return error(request, 404, visit=visit)

            return await with_db(work)

        return endpoint

    # Signing in and out ------------------------------------------------------

    def door(request: Request, *, status: int = 200, problem: str | None = None) -> Response:
        """The sign-in page, in whichever form this dashboard signs people in."""
        if microsoft is not None:
            return render(
                request,
                "sign_in_microsoft.html",
                status=status,
                problem=SIGN_IN_PROBLEMS.get(problem or ""),
            )
        return render(
            request,
            "sign_in.html",
            status=status,
            refused=problem == "refused",
            slow=problem == "slow",
        )

    def signed_in_as(response: Response, token: str, *, after_microsoft: bool = False) -> Response:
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
        if after_microsoft:
            response.delete_cookie(ATTEMPT_COOKIE, path=ATTEMPT_PATH, httponly=True, samesite="lax")
        return response

    async def sign_in_page(request: Request) -> Response:
        if request.method == "GET":

            def show(conn: sqlite3.Connection) -> Response:
                if sessions.current_session(conn, request.cookies.get(COOKIE)) is not None:
                    return RedirectResponse("/", status_code=303)
                return door(request)

            return await with_db(show)

        if not same_origin(request):
            return error(request, 403, message=STALE_FORM)
        if microsoft is not None:
            # Refused before the key is even looked at: with single sign-on
            # on, no key opens the dashboard, whoever holds it (M13-REQ-02e).
            return door(request, status=403, problem="keys")
        key = (await request.form()).get("key")

        def start(conn: sqlite3.Connection) -> Response:
            try:
                token, _ = sessions.sign_in(conn, key, limit=guess_limit)
            except AuthenticationError:
                # One message for every cause (M8-REQ-01c, ADR-0010).
                return door(request, status=401, problem="refused")
            except Throttled as slow:
                # The key was not looked at, right or wrong (ADR-0023).
                response = door(request, status=429, problem="slow")
                response.headers["Retry-After"] = str(slow.retry_after)
                return response
            return signed_in_as(RedirectResponse("/", status_code=303), token)

        return await with_db(start)

    # Signing in with Microsoft (M13, ADR-0020) -----------------------------------

    def refused(request: Request, problem: str, status: int, **why: Any) -> Response:
        log.info("sign-in refused", extra={"problem": problem, **why})
        response = door(request, status=status, problem=problem)
        response.delete_cookie(ATTEMPT_COOKIE, path=ATTEMPT_PATH, httponly=True, samesite="lax")
        return response

    async def microsoft_start(request: Request) -> Response:
        """Send the browser to Microsoft. A link, not a form: the content
        security policy's ``form-action 'self'`` would stop a form whose
        answer redirects to another site."""
        if microsoft is None:
            return error(request, 404)
        here = urlsplit(origin)
        if request.url.netloc != here.netloc:
            # The attempt cookie must be set on the host Microsoft sends the
            # browser back to, or the callback cannot find the attempt.
            return RedirectResponse(f"{origin}/sign-in/microsoft", status_code=303)

        def start(conn: sqlite3.Connection) -> Response:
            token, attempt = identities.start_attempt(conn)
            try:
                url = microsoft.authorize_url(attempt, redirect_uri)
            except SignInFailed as exc:
                identities.end_attempt(conn, attempt)
                return refused(request, "unavailable", 502, detail=str(exc))
            response = RedirectResponse(url, status_code=303)
            response.set_cookie(
                ATTEMPT_COOKIE,
                token,
                max_age=int(identities.ATTEMPT_TTL.total_seconds()),
                path=ATTEMPT_PATH,
                httponly=True,
                samesite="lax",
                secure=False,
            )
            return response

        return await with_db(start)

    async def microsoft_callback(request: Request) -> Response:
        """Microsoft sent the browser back. Check the state against this
        browser's attempt, redeem the code, check the token, then either
        start a session or ask for an enrolment code."""
        if microsoft is None:
            return error(request, 404)
        query = request.query_params

        def finish(conn: sqlite3.Connection) -> Response:
            attempt = identities.current_attempt(conn, request.cookies.get(ATTEMPT_COOKIE))
            if attempt is None:
                return refused(request, "expired", 400, why="no open attempt")
            returned = identities.mark_returned(conn, attempt, query.get("state"))
            if returned is None:
                return refused(request, "expired", 400, why="state")
            if "error" in query:
                identities.end_attempt(conn, returned)
                # Microsoft's code only; its description travels in the URL
                # and is not repeated anywhere.
                return refused(request, "cancelled", 401, error=query["error"][:64])
            code = query.get("code")
            if not code:
                identities.end_attempt(conn, returned)
                return refused(request, "expired", 400, why="no code")
            try:
                account = microsoft.redeem(code, returned, redirect_uri)
            except SignInFailed as exc:
                identities.end_attempt(conn, returned)
                return refused(request, "unavailable", 502, detail=str(exc))
            except TokenRefused as exc:
                identities.end_attempt(conn, returned)
                return refused(request, "unverified", 401, check=exc.check)
            link = identities.find_link(conn, account.tenant_id, account.object_id)
            if link is None:
                # Microsoft says who this is; nobody here has said they may
                # come in. Hold the account while they type a code.
                identities.hold_account(
                    conn,
                    returned,
                    tenant_id=account.tenant_id,
                    object_id=account.object_id,
                    username=account.username,
                )
                return render(request, "enrol.html", username=account.username, problem=None)
            try:
                token, _ = sessions.sign_in_with_identity(conn, link)
            except AuthenticationError:
                identities.end_attempt(conn, returned)
                return refused(request, "no access", 403, why="principal deactivated")
            identities.end_attempt(conn, returned)
            # A page, not a redirect: a redirect would still be part of the
            # navigation Microsoft started, and browsers would leave the new
            # Strict cookie off it. This page's link and refresh start a new
            # navigation from the dashboard itself.
            return signed_in_as(render(request, "signed_in.html"), token, after_microsoft=True)

        return await with_db(finish)

    async def enrol(request: Request) -> Response:
        """The enrolment code, typed after a first Microsoft sign-in."""
        if microsoft is None:
            return error(request, 404)
        if not same_origin(request):
            return error(request, 403, message=STALE_FORM)
        typed = (await request.form()).get("code")

        def link(conn: sqlite3.Connection) -> Response:
            attempt = identities.current_attempt(conn, request.cookies.get(ATTEMPT_COOKIE))
            if attempt is None or not attempt.holds_account:
                return refused(request, "expired", 400, why="no account held")
            assert attempt.tenant_id and attempt.object_id and attempt.username
            try:
                linked = identities.redeem_enrolment_code(
                    conn,
                    typed,
                    tenant_id=attempt.tenant_id,
                    object_id=attempt.object_id,
                    username=attempt.username,
                )
            except identities.EnrolmentRefused:
                counted = identities.count_code_try(conn, attempt)
                if counted.ended_at is not None:
                    return refused(request, "too many", 401, why="five wrong codes")
                return render(
                    request, "enrol.html", status=401, username=attempt.username, problem=WRONG_CODE
                )
            token, _ = sessions.sign_in_with_identity(conn, linked)
            identities.end_attempt(conn, attempt)
            # The form was posted from this dashboard, so the redirect is a
            # same-site navigation and carries the Strict cookie.
            return signed_in_as(RedirectResponse("/", status_code=303), token, after_microsoft=True)

        return await with_db(link)

    def sign_out_page(visit: Visit) -> Response:
        try:
            sessions.sign_out(visit.conn, visit.session)
        except ConflictError:
            log.info("session already ended", extra={"session_id": visit.session.id})
        return _to_sign_in()

    def home(visit: Visit) -> Response:
        first = next((item for item in NAV if visit.may(item.permission)), None)
        if first is None:
            return error(visit.request, 403, visit=visit)
        return RedirectResponse(first.href, status_code=303)

    # The queue -------------------------------------------------------------

    def queue_rows(visit: Visit, actions: list[ProposedAction]) -> list[dict[str, Any]]:
        """Each action with what a reviewer scans for: vendor, tier, age."""
        details: dict[int, ops.RequestDetail] = {}
        now = clock()
        rows = []
        for action in actions:
            if action.request_id not in details:
                details[action.request_id] = ops.view_request(
                    visit.conn, visit.principal, action.request_id
                )
            detail = details[action.request_id]
            facts = detail.extraction.facts if detail.extraction else None
            rows.append(
                {
                    "action": action,
                    "ref": views.action_ref(action),
                    "request_ref": views.request_ref(detail.request),
                    "sender": detail.request.sender,
                    "synthetic": views.is_synthetic(detail.request.sender),
                    "vendor": views.vendor_of(facts),
                    "kind": views.KIND_LABELS.get(action.kind, action.kind),
                    "tier": detail.assessment.assessment.tier.value if detail.assessment else None,
                    "waited": views.waited(action.created_at, now),
                }
            )
        return rows

    def queue_page(visit: Visit) -> Response:
        pending = ops.view_queue(visit.conn, visit.principal, limit=QUEUE_LIMIT)
        unknown = ops.view_actions(
            visit.conn, visit.principal, status=ActionStatus.UNKNOWN, limit=QUEUE_LIMIT
        )
        pending_rows = queue_rows(visit, pending)
        unknown_rows = queue_rows(visit, unknown)
        return render(
            visit.request,
            "queue.html",
            visit=visit,
            active="queue",
            pending=pending_rows,
            unknown=unknown_rows,
            all_synthetic=_all_synthetic([*pending_rows, *unknown_rows]),
            limit=QUEUE_LIMIT,
        )

    # The decision screen -------------------------------------------------

    def action_page(
        visit: Visit, action_id: int, *, status: int = 200, message: str | None = None
    ) -> Response:
        action = ops.view_action(visit.conn, visit.principal, action_id)
        detail = ops.view_request(visit.conn, visit.principal, action.request_id)
        case = _case(detail)
        pending = action.status is ActionStatus.PENDING
        own = action.proposed_by == visit.principal.name
        may_decide = visit.may(Permission.ACTION_DECIDE)
        queue = ops.view_queue(visit.conn, visit.principal, limit=2)
        following = next((a for a in queue if a.id != action.id), None)
        return render(
            visit.request,
            "action.html",
            visit=visit,
            active="queue",
            status=status,
            message=message,
            action=action,
            ref=views.action_ref(action),
            headline=views.headline(action, case["vendor"]),
            status_label=views.ACTION_STATUS_LABELS[action.status],
            **case,
            out=views.outgoing(action),
            approve_label=views.APPROVE_LABELS.get(action.kind, "Approve"),
            can_decide=pending and may_decide and not own,
            own_proposal=pending and may_decide and own,
            read_only=pending and not may_decide,
            can_settle=action.status is ActionStatus.UNKNOWN and may_decide,
            following=following,
        )

    def show_action(visit: Visit) -> Response:
        return action_page(visit, visit.request.path_params["action_id"])

    def decide(visit: Visit) -> Response:
        action_id = visit.request.path_params["action_id"]
        form = visit.form or FormData()
        version = _int(form.get("version"))
        decision = form.get("decision")
        ok, note = _note(form)
        if version is None or decision not in ("approved", "rejected") or not ok:
            return error(visit.request, 400, visit=visit)
        try:
            ops.decide(
                visit.conn,
                visit.principal,
                action_id,
                expected_version=version,
                decision=ActionStatus(decision),
                note=note,
            )
        except SelfApprovalError:
            return action_page(visit, action_id, status=403, message=OWN_PROPOSAL)
        except ConflictError:
            message = CHANGED_FIRST.format(what="decision")
            return action_page(visit, action_id, status=409, message=message)
        return RedirectResponse(f"/actions/{action_id}", status_code=303)

    def settle(visit: Visit) -> Response:
        action_id = visit.request.path_params["action_id"]
        form = visit.form or FormData()
        version = _int(form.get("version"))
        happened = form.get("happened")
        ok, note = _note(form)
        if version is None or happened not in ("yes", "no") or not ok:
            return error(visit.request, 400, visit=visit)
        try:
            ops.resolve(
                visit.conn,
                visit.principal,
                action_id,
                expected_version=version,
                happened=happened == "yes",
                note=note,
            )
        except ConflictError:
            message = CHANGED_FIRST.format(what="answer")
            return action_page(visit, action_id, status=409, message=message)
        return RedirectResponse(f"/actions/{action_id}", status_code=303)

    # Requests ------------------------------------------------------------

    def requests_page(visit: Visit) -> Response:
        raw = visit.request.query_params.get("status", RequestStatus.IN_REVIEW.value)
        try:
            status = RequestStatus(raw)
        except ValueError:
            return error(visit.request, 404, visit=visit)
        seen = ops.view_monitor(visit.conn, visit.principal)
        requests = ops.view_requests(visit.conn, visit.principal, status=status, limit=LIST_LIMIT)
        rows = []
        for vendor_request in requests:
            detail = ops.view_request(visit.conn, visit.principal, vendor_request.id)
            facts = detail.extraction.facts if detail.extraction else None
            rows.append(
                {
                    "request": vendor_request,
                    "ref": views.request_ref(vendor_request),
                    "vendor": views.vendor_of(facts),
                    "tier": detail.assessment.assessment.tier.value if detail.assessment else None,
                    "pending": sum(a.status is ActionStatus.PENDING for a in detail.actions),
                    "synthetic": views.is_synthetic(vendor_request.sender),
                }
            )
        tiers = [*(t.value for t in reversed(Tier)), NOT_ASSESSED]
        return render(
            visit.request,
            "requests.html",
            visit=visit,
            active="requests",
            monitor=seen,
            statuses=[(s, views.REQUEST_STATUS_LABELS[s]) for s in RequestStatus],
            current_status=status,
            status_label=views.REQUEST_STATUS_LABELS[status],
            open_by_tier=[(t, seen.open_by_tier.get(t, 0)) for t in tiers],
            oldest_waited=views.waited(seen.oldest_pending_at, clock())
            if seen.oldest_pending_at
            else None,
            rows=rows,
            all_synthetic=_all_synthetic(rows),
            limit=LIST_LIMIT,
        )

    def request_page(visit: Visit) -> Response:
        return request_view(visit, visit.request.path_params["request_id"])

    def request_view(
        visit: Visit, request_id: int, *, status: int = 200, message: str | None = None
    ) -> Response:
        detail = ops.view_request(visit.conn, visit.principal, request_id)
        history = None
        if visit.may(Permission.AUDIT_VIEW):
            entries = ops.view_audit(
                visit.conn, visit.principal, entity_type="request", entity_id=request_id
            )
            for action in detail.actions:
                entries += ops.view_audit(
                    visit.conn, visit.principal, entity_type="action", entity_id=action.id
                )
            history = [views.audit_row(e) for e in sorted(entries, key=lambda e: e.id)]
        case = _case(detail)
        rows = [
            {
                "action": a,
                "ref": views.action_ref(a),
                "kind": views.KIND_LABELS.get(a.kind, a.kind),
                "status": views.ACTION_STATUS_LABELS[a.status],
            }
            for a in detail.actions
        ]
        # Offered only where it could succeed; the operation refuses anyway
        # (ADR-0018). Open proposals are listed in place of the form.
        can_close = (
            visit.may(Permission.REQUEST_CLOSE) and detail.request.status is RequestStatus.IN_REVIEW
        )
        return render(
            visit.request,
            "request.html",
            visit=visit,
            active="requests",
            status=status,
            message=message,
            status_label=views.REQUEST_STATUS_LABELS[detail.request.status],
            actions=rows,
            can_close=can_close,
            blockers=[r for r in rows if r["action"].status in ops.OPEN_ACTION_STATUSES],
            reason_max=ops.CLOSE_REASON_MAX,
            history=history,
            **case,
        )

    def close(visit: Visit) -> Response:
        request_id = visit.request.path_params["request_id"]
        form = visit.form or FormData()
        version = _int(form.get("version"))
        reason = form.get("reason")
        if version is None or not isinstance(reason, str) or len(reason) > ops.CLOSE_REASON_MAX:
            return error(visit.request, 400, visit=visit)
        try:
            ops.close_request(
                visit.conn, visit.principal, request_id, expected_version=version, reason=reason
            )
        except CloseRefused as exc:
            message = f"The request was not closed: {exc}."
            return request_view(visit, request_id, status=409, message=message)
        except ConflictError:
            return request_view(visit, request_id, status=409, message=REQUEST_CHANGED_FIRST)
        return RedirectResponse(f"/requests/{request_id}", status_code=303)

    # The audit trail -------------------------------------------------------

    def audit_page(visit: Visit) -> Response:
        query = visit.request.query_params
        before = _int(query.get("before") or None)
        number = query.get("entity_id") or ""
        try:
            record = views.parse_record(query.get("entity_type"), number)
        except views.FilterProblem as exc:
            entries, problem, record = [], str(exc), None
        else:
            entries = ops.view_recent_audit(
                visit.conn,
                visit.principal,
                entity_type=record[0] if record else None,
                entity_id=record[1] if record else None,
                before=before,
                limit=AUDIT_PAGE + 1,
            )
            problem = None
        more = len(entries) > AUDIT_PAGE
        entries = entries[:AUDIT_PAGE]
        older = None
        if more:
            params: dict[str, Any] = {"before": entries[-1].id}
            if record is not None:
                params |= {"entity_type": record[0], "entity_id": record[1]}
            older = "/audit?" + urlencode(params)
        return render(
            visit.request,
            "audit.html",
            visit=visit,
            active="audit",
            rows=[views.audit_row(e) for e in entries],
            entity_types=views.ENTITY_TYPES,
            entity_type=record[0] if record else query.get("entity_type") or None,
            number=number,
            filtered=record is not None,
            paged=before is not None,
            problem=problem,
            older=older,
        )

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
            Route("/sign-in/microsoft", microsoft_start, methods=["GET"]),
            Route(CALLBACK_PATH, microsoft_callback, methods=["GET"]),
            Route("/sign-in/enrol", enrol, methods=["POST"]),
            Route("/sign-out", signed_in(sign_out_page), methods=["POST"]),
            Route("/", signed_in(home), methods=["GET"]),
            Route("/queue", signed_in(queue_page), methods=["GET"]),
            Route("/actions/{action_id:int}", signed_in(show_action), methods=["GET"]),
            Route("/actions/{action_id:int}/decision", signed_in(decide), methods=["POST"]),
            Route("/actions/{action_id:int}/settlement", signed_in(settle), methods=["POST"]),
            Route("/requests", signed_in(requests_page), methods=["GET"]),
            Route("/requests/{request_id:int}", signed_in(request_page), methods=["GET"]),
            Route("/requests/{request_id:int}/closure", signed_in(close), methods=["POST"]),
            Route("/audit", signed_in(audit_page), methods=["GET"]),
            Mount("/static", StaticFiles(directory=STATIC), name="static"),
            # The REST API (M9): its own errors and key checks, the same headers.
            Mount(API_PREFIX, create_api(settings, guess_limit=guess_limit)),
        ],
        exception_handlers={HTTPException: http_error, Exception: server_error},
    )
    guarded = RequestGuard(app, allowed_hosts=allowed_hosts, unlimited_prefix=f"{API_PREFIX}/")
    return SecurityHeaders(guarded)


def _all_synthetic(rows: list[dict[str, Any]]) -> bool:
    """Whether every row on a page is sample data, so one label can say so
    for all of them (M8-REQ-06c)."""
    return bool(rows) and all(row["synthetic"] for row in rows)


def _to_sign_in() -> Response:
    """Back to the sign-in page, clearing a cookie that no longer works."""
    response = RedirectResponse("/sign-in", status_code=303)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return response
