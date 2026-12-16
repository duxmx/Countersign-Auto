"""What makes a dashboard page safe to open (M8-REQ-01d, M8-REQ-07).

Five defences, each cheap and each tested:

* **Headers on every response.** The policy allows styles, fonts and images
  from the app itself and nothing else, with no script source at all: the
  dashboard has no JavaScript (ADR-0014), so an email that slipped markup
  past the template escaping still could not run anything. The middleware
  wraps the whole application, outside Starlette's own error handling, so
  even an unexpected 500 carries the headers.
* **A per-session CSRF token** on every form that changes state, compared
  in constant time.
* **A same-origin check** on every POST, sign-in included. Browsers send an
  ``Origin`` header with a form post; one from another site is refused.
  This covers the sign-in form, which has no session and so no token yet.

* **A known host.** When served by ``countersign web``, a request whose
  ``Host`` is not the dashboard's own is refused. A page on another site
  can point its own name at 127.0.0.1 (DNS rebinding) and so reach a
  server that only listens locally; it cannot make the browser send the
  dashboard's name.
* **A small form.** A dashboard form is a key, a code or a short note.
  A body over ``MAX_FORM_BYTES`` is refused before it is parsed, so the
  sign-in form, which anyone who can reach the port may post, cannot be
  used to fill memory. The REST API keeps its own, larger limit.

The referrer policy is ``same-origin``, not ``no-referrer``, both in the
header and in the ``<meta name="referrer">`` of ``base.html``, which
overrides the header. Under ``no-referrer`` a browser sends
``Origin: null`` even on a post to the same site, so the check above
refused every form, sign-in included, in a real browser. The test client
sends whatever ``Origin`` a test gives it, so only a browser showed it.
``same-origin`` still sends no referrer to another site, and a post from
another site still arrives as ``null`` or that site's origin, which the
check refuses.
"""

from __future__ import annotations

import hmac
from collections.abc import Collection

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'none'",
        "style-src 'self'",
        "font-src 'self'",
        "img-src 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
    )
)

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

STATIC_PREFIX = "/static/"

# A key, an enrolment code, or a note of at most 2,000 characters with a
# token and a version: far under this.
MAX_FORM_BYTES = 64 * 1024


class SecurityHeaders:
    """ASGI middleware that adds ``SECURITY_HEADERS`` to every HTTP response.

    Pages also get ``Cache-Control: no-store``: they show vendor requests
    and who decided what, and the back button after signing out must not
    bring them back from the browser's cache. Static files may be cached.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cacheable = scope["path"].startswith(STATIC_PREFIX)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if not cacheable:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def same_origin(request: Request) -> bool:
    """Whether a POST came from this dashboard. No ``Origin`` header passes:
    browsers always send one on a form post, and a client that leaves it out
    is not a browser a cross-site page could drive."""
    origin = Headers(scope=request.scope).get("origin")
    if origin is None:
        return True
    own = f"{request.url.scheme}://{request.url.netloc}"
    return hmac.compare_digest(origin.encode(), own.encode())


def csrf_matches(expected: str, submitted: object) -> bool:
    """Whether a form's CSRF token is the session's, in constant time."""
    if not isinstance(submitted, str) or not submitted:
        return False
    return hmac.compare_digest(submitted.encode(), expected.encode())


class RequestGuard:
    """ASGI middleware that refuses a request for an unknown host, or a
    dashboard form too large to be one, before the application sees it.

    ``allowed_hosts`` are ``Host`` header values, port included; None
    skips the check, for an app mounted somewhere that already makes it.
    Paths under ``unlimited_prefix`` (the REST API) keep their own limit.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: Collection[str] | None = None,
        unlimited_prefix: str | None = None,
        limit: int = MAX_FORM_BYTES,
    ) -> None:
        self.app = app
        self.allowed_hosts = (
            None if allowed_hosts is None else frozenset(h.lower() for h in allowed_hosts)
        )
        self.unlimited_prefix = unlimited_prefix
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if self.allowed_hosts is not None:
            if headers.get("host", "").lower() not in self.allowed_hosts:
                refusal = PlainTextResponse("This address is not the dashboard's.", 400)
                await refusal(scope, receive, send)
                return
        if self.unlimited_prefix and scope["path"].startswith(self.unlimited_prefix):
            await self.app(scope, receive, send)
            return
        declared = headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.limit):
            refusal = PlainTextResponse("That form is too large.", 413)
            await refusal(scope, receive, send)
            return

        received = 0

        async def counted() -> Message:
            # A body that declares no length, or less than it sends.
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise HTTPException(413)
            return message

        await self.app(scope, counted, send)
