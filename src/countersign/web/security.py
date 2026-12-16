"""What makes a dashboard page safe to open (M8-REQ-01d, M8-REQ-07).

Three defences, each cheap and each tested:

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

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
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
