"""Microsoft Graph: tokens, paging, malformed messages and sending. Run
against the emulator in ``fakes/graph.py``; never against a live tenant."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx2
import pytest
from fakes.graph import FakeGraph
from fakes.wiring import http_service

from countersign.connectors import (
    ConnectorRejected,
    InboundEmail,
    OutboundEmail,
    OutcomeUnknown,
    UnexpectedResponse,
)
from countersign.connectors.graph import AppToken, GraphMailbox

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


def mailbox(
    fake, *, secret: str | None = None, clock=None, page_size: int = 50, transport=None, **kw
):
    http = http_service("graph", transport or fake, **kw)
    return GraphMailbox(
        http,
        token=AppToken(
            http,
            tenant_id=fake.tenant_id,
            client_id=fake.client_id,
            client_secret=secret if secret is not None else fake.client_secret,
            clock=clock or Clock(),
        ),
        mailbox=fake.mailbox,
        page_size=page_size,
    )


def email(n: int, minutes: int = 0) -> InboundEmail:
    return InboundEmail(
        message_id=f"<m{n}@x.example>",
        sender=f"r{n}@corp.example",
        subject=f"Vendor {n}",
        body="Please onboard.",
        received_at=T0 + timedelta(minutes=minutes),
    )


def graph_requests(fake: FakeGraph) -> list[httpx2.Request]:
    return [r for r in fake.requests if r.url.host == "graph.microsoft.com"]


def test_the_token_request_is_the_client_credentials_grant(fake):
    """Covers: M5-REQ-06b, M5-REQ-06c"""
    mailbox(fake).fetch_since(None)
    token_request = fake.requests[0]
    assert str(token_request.url) == (
        f"https://login.microsoftonline.com/{fake.tenant_id}/oauth2/v2.0/token"
    )
    form = {k: v[0] for k, v in parse_qs(token_request.content.decode()).items()}
    assert form == {
        "client_id": fake.client_id,
        "client_secret": fake.client_secret,
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
    }
    assert graph_requests(fake)[0].headers["Authorization"] == "Bearer emulated-access-token-1"


def test_the_token_is_reused_until_shortly_before_it_expires(fake):
    """Covers: M5-REQ-06b"""
    clock = Clock()
    box = mailbox(fake, clock=clock)
    box.fetch_since(None)
    box.fetch_since(None)
    assert fake.token_requests == 1
    clock.now += fake.expires_in - 61
    box.fetch_since(None)
    assert fake.token_requests == 1
    clock.now += 1  # inside the last minute: refresh before it can lapse
    box.fetch_since(None)
    assert fake.token_requests == 2


def test_listing_asks_for_text_bodies_oldest_first_from_a_time(fake):
    """Covers: M5-REQ-06b, M5-REQ-06c"""
    mailbox(fake).fetch_since(datetime(2026, 12, 11, 10, 30, 15, 999_000, tzinfo=UTC))
    (listing,) = graph_requests(fake)
    assert listing.url.path == f"/v1.0/users/{fake.mailbox}/mailFolders/inbox/messages"
    assert listing.headers["Prefer"] == 'outlook.body-content-type="text"'
    params = listing.url.params
    # Rounded down to the second, so the filter stays inclusive.
    assert params["$filter"] == "receivedDateTime ge 2026-12-11T10:30:15Z"
    assert params["$orderby"] == "receivedDateTime asc"
    assert set(params["$select"].split(",")) >= {"internetMessageId", "from", "body"}


def test_every_page_is_followed(fake):
    """Covers: M5-REQ-06b"""
    for n in range(7):
        fake.deliver(email(n, minutes=n))
    batch = mailbox(fake, page_size=3).fetch_since(None)
    assert [m.message_id for m in batch.emails] == [f"<m{n}@x.example>" for n in range(7)]
    assert len(graph_requests(fake)) == 3


def test_a_page_link_to_another_host_is_not_followed(fake):
    """The bearer token travels with the request, so it must never be sent
    to a host other than Graph.

    Covers: M5-REQ-06b, M5-REQ-05b
    """

    def hostile(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx2.Response(
                200, json={"value": [], "@odata.nextLink": "https://attacker.example/v1.0/x"}
            )
        return fake(request)

    with pytest.raises(UnexpectedResponse, match="leaves Graph"):
        mailbox(fake, transport=hostile).fetch_since(None)
    assert all(r.url.host != "attacker.example" for r in fake.requests)


def test_a_bad_message_is_rejected_alone(fake):
    """Covers: M5-REQ-07c"""
    fake.deliver(email(1, minutes=0))
    fake.deliver_raw(
        {
            "internetMessageId": "<draft@x.example>",
            "subject": "no sender",
            "body": {"contentType": "text", "content": "x"},
            "receivedDateTime": "2026-12-11T09:01:00Z",
        }
    )
    fake.deliver(email(3, minutes=2))
    batch = mailbox(fake).fetch_since(None)
    assert [m.message_id for m in batch.emails] == ["<m1@x.example>", "<m3@x.example>"]
    (rejected,) = batch.rejected
    assert rejected.source_id == "AAMkAG0002="
    assert rejected.reason.startswith("from")


def test_a_wrong_client_secret_is_rejected_without_echoing_it(fake, caplog):
    """Covers: M5-REQ-03c, M5-REQ-04c, M5-REQ-05b"""
    with caplog.at_level("DEBUG"), pytest.raises(ConnectorRejected) as caught:
        mailbox(fake, secret="wrong-secret-value-9").fetch_since(None)
    assert caught.value.status == 401
    assert caught.value.operation == "get_token"
    assert "AADSTS7000215" in str(caught.value)
    assert "wrong-secret-value-9" not in str(caught.value)
    assert "wrong-secret-value-9" not in caplog.text


def test_send_posts_the_documented_body(fake):
    """Covers: M5-REQ-06b, M5-REQ-06c"""
    mailbox(fake).send(
        OutboundEmail(to=("a@vendor.example", "b@vendor.example"), subject="Q", body="Q1")
    )
    (send,) = graph_requests(fake)
    assert send.method == "POST"
    assert send.url.path == f"/v1.0/users/{fake.mailbox}/sendMail"
    assert json.loads(send.content) == {
        "message": {
            "subject": "Q",
            "body": {"contentType": "Text", "content": "Q1"},
            "toRecipients": [
                {"emailAddress": {"address": "a@vendor.example"}},
                {"emailAddress": {"address": "b@vendor.example"}},
            ],
        },
        "saveToSentItems": True,
    }


@pytest.mark.parametrize("failure", [504, httpx2.ReadTimeout])
def test_send_is_not_repeated_after_an_ambiguous_failure(fake, failure):
    """Graph may have sent the mail before the failure. sendMail has no
    lookup, so the outcome goes back to a person rather than risk a second
    email to the vendor.

    Covers: M5-REQ-03d, ADR-0011
    """
    box = mailbox(fake)
    box.fetch_since(None)  # fetch the token first, so the failure hits sendMail
    fake.failures.add(failure, method="POST", after_acting=True)
    with pytest.raises(OutcomeUnknown):
        box.send(OutboundEmail(to=("a@vendor.example",), subject="Q", body="Q1"))
    assert len(fake.sent_bodies) == 1
    sends = [r for r in graph_requests(fake) if r.method == "POST"]
    assert len(sends) == 1


def test_a_throttled_send_is_retried(fake):
    """Covers: M5-REQ-03d"""
    box = mailbox(fake)
    box.fetch_since(None)
    fake.failures.add(429, method="POST", retry_after="3")
    box.send(OutboundEmail(to=("a@vendor.example",), subject="Q", body="Q1"))
    assert len(fake.sent_bodies) == 1


def test_the_secret_is_not_in_the_repr(fake):
    """Covers: M5-REQ-05b"""
    assert fake.client_secret not in repr(mailbox(fake))


def test_a_poll_stops_at_the_page_limit_and_the_next_one_continues(fake, monkeypatch, caplog):
    """Oldest first, so the next poll, which starts from the newest message
    stored, picks up where this one stopped.

    Covers: M5-REQ-06b, M5-REQ-07b
    """
    monkeypatch.setattr("countersign.connectors.graph.MAX_PAGES", 2)
    for n in range(5):
        fake.deliver(email(n, minutes=n))
    box = mailbox(fake, page_size=2)
    with caplog.at_level("WARNING", logger="countersign.connectors"):
        first = box.fetch_since(None)
    assert [m.message_id for m in first.emails] == [f"<m{n}@x.example>" for n in range(4)]
    assert "page limit" in caplog.text
    rest = box.fetch_since(first.emails[-1].received_at)
    assert [m.message_id for m in rest.emails] == ["<m3@x.example>", "<m4@x.example>"]


# As a signed-in person (/me), the way the live check reaches a real mailbox


def signed_in(fake, *, page_size: int = 50) -> GraphMailbox:
    token = fake.issue_user_token()
    return GraphMailbox(
        http_service("graph", fake), token=lambda: token, mailbox=None, page_size=page_size
    )


def test_a_signed_in_mailbox_reads_its_own_inbox_page_by_page(fake):
    """The listing, paging and parsing are the code the app-only path runs;
    only the path changes.

    Covers: M5-REQ-06b"""
    for n in range(3):
        fake.deliver(email(n, n))
    batch = signed_in(fake, page_size=2).fetch_since(None)
    assert [e.message_id for e in batch.emails] == [
        "<m0@x.example>",
        "<m1@x.example>",
        "<m2@x.example>",
    ]
    paths = [r.url.path for r in graph_requests(fake)]
    assert paths == ["/v1.0/me/mailFolders/inbox/messages"] * 2
    assert fake.token_requests == 0  # no app token is asked for


def test_a_signed_in_mailbox_sends_as_its_user(fake):
    """Covers: M5-REQ-06b"""
    signed_in(fake).send(OutboundEmail(to=("r@corp.example",), subject="Hello", body="Hi"))
    (request,) = graph_requests(fake)
    assert (request.method, request.url.path) == ("POST", "/v1.0/me/sendMail")
    assert [m.subject for m in fake.sent()] == ["Hello"]
