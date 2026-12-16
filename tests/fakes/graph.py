"""An in-memory Microsoft Graph mailbox and identity platform token endpoint.

Implements only what ``GraphMailbox`` and ``scripts/graph_live_check.py``
call, from the public documentation: the client-credentials token request;
the device authorization grant on the ``consumers`` authority, for a
person's sign-in; listing inbox messages with ``$filter=receivedDateTime
ge ...``, ``$orderby``, ``$top`` and ``@odata.nextLink`` paging; ``sendMail``;
and ``GET /me``. An app token reaches ``/users/{mailbox}``, a person's token
only ``/me``. Mail sent to the mailbox's own address arrives in its inbox.
Tokens can be expired on demand to test the cache.
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode

import httpx2

from countersign.connectors.graph import AppToken, GraphMailbox
from countersign.connectors.http import HttpService
from countersign.connectors.models import InboundEmail, OutboundEmail
from fakes.failures import FailureQueue

LOGIN = "login.microsoftonline.com"
GRAPH = "graph.microsoft.com"
SCOPE = "https://graph.microsoft.com/.default"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


def _error(status: int, code: str, message: str) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"code": code, "message": message}})


class FakeGraph:
    def __init__(
        self,
        *,
        tenant_id: str = "11111111-2222-3333-4444-555555555555",
        client_id: str = "66666666-7777-8888-9999-000000000000",
        client_secret: str = "emulator-client-secret-1",
        mailbox: str = "vendor-intake@corp.example",
        expires_in: int = 3599,
        public_client_id: str = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        pending_polls: int = 2,
    ) -> None:
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.client_secret = client_secret
        self.mailbox = mailbox
        self.expires_in = expires_in
        self.messages: list[dict[str, Any]] = []
        self.sent_bodies: list[dict[str, Any]] = []
        self.requests: list[httpx2.Request] = []
        self.token_requests = 0
        self.failures = FailureQueue()
        self._valid_tokens: set[str] = set()
        self._ids = itertools.count(1)
        # The person's sign-in: an app registered as a public client, the
        # polls answered "pending" before the person finishes, and whether
        # they decline instead.
        self.public_client_id = public_client_id
        self.pending_polls = pending_polls
        self.declines = False
        # What the token says it grants; None means what the sign-in asked for.
        self.granted_scope: str | None = None
        # Whether mail sent to the mailbox's own address arrives.
        self.delivers_to_self = True
        self.device_code_requests: list[dict[str, str]] = []
        self._user_tokens: set[str] = set()
        self._now = datetime.now(UTC).replace(microsecond=0)

    # The outside world --------------------------------------------------------

    def deliver(self, email: InboundEmail) -> None:
        self.deliver_raw(
            {
                "internetMessageId": email.message_id,
                "subject": email.subject,
                "from": {"emailAddress": {"name": "", "address": email.sender}},
                "body": {"contentType": "text", "content": email.body},
                "receivedDateTime": email.received_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )

    def deliver_raw(self, message: dict[str, Any]) -> None:
        """Store a message exactly as given, for malformed cases."""
        self.messages.append({"id": f"AAMkAG{next(self._ids):04d}=", **message})

    def sent(self) -> list[OutboundEmail]:
        return [
            OutboundEmail(
                to=tuple(r["emailAddress"]["address"] for r in body["message"]["toRecipients"]),
                subject=body["message"]["subject"],
                body=body["message"]["body"]["content"],
            )
            for body in self.sent_bodies
        ]

    def issue_user_token(self) -> str:
        """A person's token, as if they had signed in already."""
        token = f"emulated-user-token-direct-{next(self._ids)}"
        self._user_tokens.add(token)
        return token

    def expire_tokens(self) -> None:
        self._valid_tokens.clear()
        self._user_tokens.clear()

    # Transport ----------------------------------------------------------------

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.failures.run(request, self._handle)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host == LOGIN:
            if request.url.path.startswith("/consumers/"):
                return self._consumer(request)
            return self._token(request)
        if request.url.host != GRAPH:
            return _error(400, "BadHost", "unknown host")
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self._valid_tokens | self._user_tokens:
            return _error(401, "InvalidAuthenticationToken", "Access token is empty or invalid.")
        raw_path, _, raw_query = request.url.raw_path.decode().partition("?")
        segments = [unquote(s) for s in raw_path.strip("/").split("/")]
        if segments[:2] == ["v1.0", "me"]:
            if token not in self._user_tokens:
                # An app-only token has no signed-in user for /me to mean.
                return _error(400, "BadRequest", "/me request is only valid with delegated flow.")
            rest = segments[2:]
        elif segments[:2] == ["v1.0", "users"] and len(segments) >= 4:
            if token not in self._valid_tokens:
                return _error(403, "ErrorAccessDenied", "Access is denied.")
            if segments[2] != self.mailbox:
                return _error(404, "ErrorInvalidUser", "The requested user is invalid.")
            rest = segments[3:]
        else:
            return _error(400, "BadRequest", "Unsupported path")
        if request.method == "GET" and rest == []:
            return httpx2.Response(
                200, json={"mail": None, "userPrincipalName": self.mailbox, "id": "0123abcd"}
            )
        if request.method == "GET" and rest == ["mailFolders", "inbox", "messages"]:
            return self._list(request, raw_query, segments[:2] == ["v1.0", "me"])
        if request.method == "POST" and rest == ["sendMail"]:
            return self._send(request)
        return _error(400, "BadRequest", "Unsupported request")

    def _consumer(self, request: httpx2.Request) -> httpx2.Response:
        """The device authorization grant, as for a personal account."""
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if request.method != "POST" or form.get("client_id") != self.public_client_id:
            return httpx2.Response(
                400,
                json={
                    "error": "unauthorized_client",
                    "error_description": "AADSTS700016: Application not found.",
                },
            )
        if request.url.path == "/consumers/oauth2/v2.0/devicecode":
            self.device_code_requests.append(form)
            return httpx2.Response(
                200,
                json={
                    "device_code": "emulated-device-code",
                    "user_code": "EMUL8TOR",
                    "verification_uri": "https://microsoft.com/devicelogin",
                    "expires_in": 900,
                    "interval": 5,
                    "message": "To sign in, use a web browser.",
                },
            )
        if request.url.path != "/consumers/oauth2/v2.0/token":
            return httpx2.Response(404, json={"error": "not_found"})
        if form.get("grant_type") != DEVICE_GRANT or form.get("device_code") != (
            "emulated-device-code"
        ):
            return httpx2.Response(
                400, json={"error": "invalid_grant", "error_description": "AADSTS70000: bad grant"}
            )
        if self.declines:
            return httpx2.Response(
                400,
                json={
                    "error": "authorization_declined",
                    "error_description": "AADSTS70000: The user declined.",
                },
            )
        if self.pending_polls > 0:
            self.pending_polls -= 1
            return httpx2.Response(
                400,
                json={
                    "error": "authorization_pending",
                    "error_description": "AADSTS70016: Authorization is still pending.",
                },
            )
        self.token_requests += 1
        token = f"emulated-user-token-{self.token_requests}"
        self._user_tokens.add(token)
        return httpx2.Response(
            200,
            json={
                "token_type": "Bearer",
                "scope": self.granted_scope
                if self.granted_scope is not None
                else self.device_code_requests[-1].get("scope", ""),
                "expires_in": self.expires_in,
                "access_token": token,
            },
        )

    def _token(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path != f"/{self.tenant_id}/oauth2/v2.0/token" or request.method != "POST":
            return httpx2.Response(
                400,
                json={
                    "error": "invalid_request",
                    "error_description": "AADSTS900144: bad token request",
                },
            )
        if request.headers.get("Content-Type") != "application/x-www-form-urlencoded":
            return httpx2.Response(
                400, json={"error": "invalid_request", "error_description": "form body required"}
            )
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if form.get("grant_type") != "client_credentials" or form.get("scope") != SCOPE:
            return httpx2.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": "AADSTS70000: wrong grant or scope",
                },
            )
        if (
            form.get("client_id") != self.client_id
            or form.get("client_secret") != self.client_secret
        ):
            return httpx2.Response(
                401,
                json={
                    "error": "invalid_client",
                    "error_description": "AADSTS7000215: Invalid client secret provided.",
                },
            )
        self.token_requests += 1
        token = f"emulated-access-token-{self.token_requests}"
        self._valid_tokens.add(token)
        return httpx2.Response(
            200, json={"token_type": "Bearer", "expires_in": self.expires_in, "access_token": token}
        )

    def _list(self, request: httpx2.Request, raw_query: str, me: bool = False) -> httpx2.Response:
        if request.headers.get("Prefer") != 'outlook.body-content-type="text"':
            return _error(400, "BadRequest", "test emulator expects plain-text bodies")
        query = {k: v[0] for k, v in parse_qs(raw_query).items()}
        rows = list(self.messages)
        if "$filter" in query:
            field, op, value = query["$filter"].split(" ")
            if field != "receivedDateTime" or op != "ge":
                return _error(400, "BadRequest", "Unsupported filter")
            bound = datetime.fromisoformat(value)
            rows = [m for m in rows if _received(m) is not None and _received(m) >= bound]
        if query.get("$orderby") == "receivedDateTime asc":
            rows.sort(key=lambda m: m.get("receivedDateTime", ""))
        top, skip = int(query.get("$top", "10")), int(query.get("$skip", "0"))
        page = rows[skip : skip + top]
        if "$select" in query:
            fields = query["$select"].split(",")
            page = [{f: m[f] for f in fields if f in m} for m in page]
        body: dict[str, Any] = {"value": page}
        if skip + top < len(rows):
            next_query = {**query, "$skip": str(skip + top)}
            owner = "me" if me else f"users/{quote(self.mailbox, safe='@')}"
            body["@odata.nextLink"] = (
                f"https://{GRAPH}/v1.0/{owner}/mailFolders/inbox/messages?{urlencode(next_query)}"
            )
        return httpx2.Response(200, json=body)

    def _send(self, request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("Content-Type") != "application/json":
            return _error(415, "UnsupportedMediaType", "JSON required")
        body = json.loads(request.content)
        message = body.get("message", {})
        if set(body) - {"message", "saveToSentItems"} or set(message) - {
            "subject",
            "body",
            "toRecipients",
        }:
            return _error(400, "BadRequest", "Unknown fields")
        if not message.get("toRecipients") or message.get("body", {}).get("contentType") not in (
            "Text",
            "HTML",
        ):
            return _error(400, "ErrorInvalidRecipients", "At least one recipient is not valid.")
        self.sent_bodies.append(body)
        recipients = {r["emailAddress"]["address"].casefold() for r in message["toRecipients"]}
        if self.delivers_to_self and self.mailbox.casefold() in recipients:
            self._now += timedelta(seconds=1)
            self.deliver_raw(
                {
                    "internetMessageId": f"<sent-{next(self._ids)}@outlook.example>",
                    "subject": message["subject"],
                    "from": {"emailAddress": {"name": "", "address": self.mailbox}},
                    "body": {"contentType": "text", "content": message["body"]["content"]},
                    "receivedDateTime": self._now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        return httpx2.Response(202)


def app_mailbox(fake: FakeGraph, http: HttpService, *, page_size: int = 50) -> GraphMailbox:
    """The connector as Countersign builds it, app-only, against ``fake``."""
    token = AppToken(
        http,
        tenant_id=fake.tenant_id,
        client_id=fake.client_id,
        client_secret=fake.client_secret,
    )
    return GraphMailbox(http, token=token, mailbox=fake.mailbox, page_size=page_size)


def _received(message: dict[str, Any]) -> datetime | None:
    value = message.get("receivedDateTime")
    return datetime.fromisoformat(value) if isinstance(value, str) else None
