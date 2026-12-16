"""Mail through Microsoft Graph, as an app with its own identity (M5-REQ-06b).

**Tested against an emulator; the app-only path never against a live
tenant.** The tests run this code against ``tests/fakes/graph.py``, an
in-memory emulator written from the public Microsoft Graph and identity
platform documentation. A misreading of that documentation would pass both.

Getting the token is apart from using it. ``AppToken`` is how Countersign
runs: the app's own identity, for a shared mailbox. A mailbox built with
``mailbox=None`` reads and sends as whoever the token belongs to
(``/me``): ``scripts/graph_live_check.py`` uses that with a person's
sign-in, the one way to reach a real mailbox without an organisation's
tenant. Listing, paging, parsing and sending are the same code either way,
so a live run of the script tests them; it does not test ``AppToken`` or
the application permissions. It has been run once against a personal
Outlook.com mailbox, and every check held (``docs/graph-live-run.md``).

Calls used:

* ``POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token``,
  client-credentials grant, for an app-only token. It is reused until a
  minute before it expires.
* ``GET /v1.0/users/{mailbox}/mailFolders/inbox/messages`` (or
  ``/v1.0/me/...``) with ``$filter``, ``$orderby``, ``$select`` and ``$top``,
  following ``@odata.nextLink``.
* ``POST /v1.0/users/{mailbox}/sendMail`` (or ``/v1.0/me/sendMail``), which
  answers 202 with no body.

The app needs the ``Mail.Read`` and ``Mail.Send`` application permissions,
which an Exchange administrator should limit to the one mailbox.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from countersign.connectors.errors import UnexpectedResponse
from countersign.connectors.http import HttpService
from countersign.connectors.models import (
    InboundEmail,
    MailBatch,
    OutboundEmail,
    RejectedMessage,
)

log = logging.getLogger(__name__)

SERVICE = "graph"
GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
SCOPE = "https://graph.microsoft.com/.default"
# Refresh this long before the token's stated expiry, so a token never
# expires between being checked and being used.
TOKEN_MARGIN_S = 60
SELECT = "id,internetMessageId,subject,from,body,receivedDateTime"
# A poll stops after this many pages; the rest arrive on the next poll,
# which starts from the newest message stored.
MAX_PAGES = 20


class _Token(BaseModel):
    model_config = ConfigDict(extra="ignore")

    access_token: str = Field(min_length=1)
    expires_in: int = Field(gt=0)


class _Page(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    value: list[dict[str, Any]]
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class _Address(BaseModel):
    model_config = ConfigDict(extra="ignore")
    address: str


class _From(BaseModel):
    model_config = ConfigDict(extra="ignore")
    emailAddress: _Address


class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore")
    content: str = ""


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str
    internetMessageId: str
    subject: str | None = None
    sender: _From = Field(alias="from")
    body: _Body | None = None
    receivedDateTime: AwareDatetime


class AppToken:
    """An app-only token, by the client-credentials grant, reused until a
    minute before it expires."""

    def __init__(
        self,
        http: HttpService,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._token_url = f"{LOGIN}/{quote(tenant_id, safe='')}/oauth2/v2.0/token"
        self._form = {
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": SCOPE,
            "grant_type": "client_credentials",
        }
        self._clock = clock
        self._token: str | None = None
        self._token_expires = 0.0

    def __repr__(self) -> str:
        return "AppToken()"

    def __call__(self) -> str:
        if self._token is None or self._clock() >= self._token_expires:
            # Asking for a token changes nothing, so it is retried as a read.
            response = self._http.call(
                "get_token", "POST", self._token_url, changes_state=False, data=self._form
            )
            token = self._http.parse(_Token, self._http.json(response, "get_token"), "get_token")
            self._token = token.access_token
            self._token_expires = self._clock() + token.expires_in - TOKEN_MARGIN_S
        return self._token


class GraphMailbox:
    service = SERVICE

    def __init__(
        self,
        http: HttpService,
        *,
        token: Callable[[], str],
        mailbox: str | None,
        page_size: int = 50,
    ) -> None:
        """``mailbox`` is the shared mailbox an app-only token reads; ``None``
        means the token's own user (``/me``)."""
        self._http = http
        self._token = token
        self._user = (
            f"{GRAPH}/me" if mailbox is None else f"{GRAPH}/users/{quote(mailbox, safe='@')}"
        )
        self._page_size = page_size

    def __repr__(self) -> str:
        return f"GraphMailbox(user={self._user!r})"

    def fetch_since(self, since: datetime | None) -> MailBatch:
        params: dict[str, str] | None = {
            "$select": SELECT,
            "$orderby": "receivedDateTime asc",
            "$top": str(self._page_size),
        }
        if since is not None:
            # Whole seconds, rounded down, so the filter stays inclusive.
            stamp = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            params["$filter"] = f"receivedDateTime ge {stamp}"
        url: str | None = f"{self._user}/mailFolders/inbox/messages"
        emails: list[InboundEmail] = []
        rejected: list[RejectedMessage] = []
        for _ in range(MAX_PAGES):
            if url is None:
                break
            response = self._http.call(
                "fetch_mail",
                "GET",
                url,
                changes_state=False,
                params=params,
                headers={**self._auth(), "Prefer": 'outlook.body-content-type="text"'},
            )
            page = self._http.parse(_Page, self._http.json(response, "fetch_mail"), "fetch_mail")
            for raw in page.value:
                message = _to_email(raw)
                (emails if isinstance(message, InboundEmail) else rejected).append(message)
            url, params = self._next(page.next_link), None
        else:
            if url is not None:
                log.warning("mail poll stopped at the page limit", extra={"pages": MAX_PAGES})
        return MailBatch(emails=tuple(emails), rejected=tuple(rejected))

    def send(self, email: OutboundEmail) -> None:
        self._http.call(
            "send_mail",
            "POST",
            f"{self._user}/sendMail",
            changes_state=True,
            headers=self._auth(),
            json={
                "message": {
                    "subject": email.subject,
                    "body": {"contentType": "Text", "content": email.body},
                    "toRecipients": [{"emailAddress": {"address": a}} for a in email.to],
                },
                "saveToSentItems": True,
            },
        )

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token()}"}

    def _next(self, link: str | None) -> str | None:
        """Follow a page link only back to Graph: the bearer token goes with
        it, and must never be sent to another host."""
        if link is None:
            return None
        if not link.startswith(GRAPH + "/"):
            raise UnexpectedResponse(SERVICE, "fetch_mail", "next page link leaves Graph")
        return link


def _to_email(raw: dict[str, Any]) -> InboundEmail | RejectedMessage:
    """One Graph message as an ``InboundEmail``, or the reason it cannot be.

    One bad message is rejected on its own; the rest of the page still
    arrives (M5-REQ-07c).
    """
    source_id = str(raw.get("id") or "unknown")
    try:
        message = _Message.model_validate(raw)
        return InboundEmail(
            message_id=message.internetMessageId,
            sender=message.sender.emailAddress.address,
            subject=message.subject or "",
            body=message.body.content if message.body else "",
            received_at=message.receivedDateTime,
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "message"
        return RejectedMessage(source_id=source_id, reason=f"{where}: {first['msg']}")
