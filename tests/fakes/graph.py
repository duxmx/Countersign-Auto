"""An in-memory Microsoft Graph mailbox and identity platform token endpoint.

Implements only what ``GraphMailbox`` calls, from the public documentation:
the client-credentials token request, listing inbox messages with
``$filter=receivedDateTime ge ...``, ``$orderby``, ``$top`` and
``@odata.nextLink`` paging, and ``sendMail``. Tokens can be expired on
demand to test the cache.
"""

from __future__ import annotations

import itertools
import json
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode

import httpx2

from countersign.connectors.models import InboundEmail, OutboundEmail
from fakes.failures import FailureQueue

LOGIN = "login.microsoftonline.com"
GRAPH = "graph.microsoft.com"
SCOPE = "https://graph.microsoft.com/.default"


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

    def expire_tokens(self) -> None:
        self._valid_tokens.clear()

    # Transport ----------------------------------------------------------------

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.failures.run(request, self._handle)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host == LOGIN:
            return self._token(request)
        if request.url.host != GRAPH:
            return _error(400, "BadHost", "unknown host")
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth.removeprefix("Bearer ") not in self._valid_tokens:
            return _error(401, "InvalidAuthenticationToken", "Access token is empty or invalid.")
        raw_path, _, raw_query = request.url.raw_path.decode().partition("?")
        segments = [unquote(s) for s in raw_path.strip("/").split("/")]
        if segments[:2] != ["v1.0", "users"] or len(segments) < 4:
            return _error(400, "BadRequest", "Unsupported path")
        if segments[2] != self.mailbox:
            return _error(404, "ErrorInvalidUser", "The requested user is invalid.")
        if request.method == "GET" and segments[3:] == ["mailFolders", "inbox", "messages"]:
            return self._list(request, raw_query)
        if request.method == "POST" and segments[3:] == ["sendMail"]:
            return self._send(request)
        return _error(400, "BadRequest", "Unsupported request")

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

    def _list(self, request: httpx2.Request, raw_query: str) -> httpx2.Response:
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
            body["@odata.nextLink"] = (
                f"https://{GRAPH}/v1.0/users/{quote(self.mailbox, safe='@')}"
                f"/mailFolders/inbox/messages?{urlencode(next_query)}"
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
        return httpx2.Response(202)


def _received(message: dict[str, Any]) -> datetime | None:
    value = message.get("receivedDateTime")
    return datetime.fromisoformat(value) if isinstance(value, str) else None
