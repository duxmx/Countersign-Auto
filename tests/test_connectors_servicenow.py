"""ServiceNow: the requests it sends, the states it reads, and how it avoids
opening a ticket twice. Run against the emulator in ``fakes/servicenow.py``;
never against a live instance."""

from __future__ import annotations

import base64
import json

import httpx2
import pytest
from fakes.servicenow import FakeServiceNow
from fakes.wiring import http_service

from countersign.connectors import (
    ConnectorRejected,
    ConnectorUnavailable,
    OutcomeUnknown,
    TicketDraft,
    TicketPriority,
    TicketStatus,
    UnexpectedResponse,
)
from countersign.connectors.servicenow import ServiceNowTicketSystem


@pytest.fixture
def fake() -> FakeServiceNow:
    return FakeServiceNow()


def system(
    fake: FakeServiceNow, *, password: str | None = None, **kwargs
) -> ServiceNowTicketSystem:
    auth = (fake.username, password if password is not None else fake.password)
    return ServiceNowTicketSystem(
        http_service("servicenow", fake, base_url=fake.instance, auth=auth, **kwargs)
    )


def draft(key: str = "action-1", priority: TicketPriority = TicketPriority.HIGH) -> TicketDraft:
    return TicketDraft(
        idempotency_key=key,
        summary="Vendor risk review: Acme Labs",
        description="Tier HIGH.",
        priority=priority,
    )


def posts(fake: FakeServiceNow) -> list[httpx2.Request]:
    return [r for r in fake.requests if r.method == "POST"]


def test_create_sends_the_documented_request(fake):
    """Covers: M5-REQ-06a, M5-REQ-06c"""
    system(fake).create_ticket(draft(priority=TicketPriority.LOW))
    (post,) = posts(fake)
    assert post.url.path == "/api/now/table/incident"
    assert post.headers["Content-Type"] == "application/json"
    assert post.headers["Accept"] == "application/json"
    token = base64.b64encode(f"{fake.username}:{fake.password}".encode()).decode()
    assert post.headers["Authorization"] == f"Basic {token}"
    assert json.loads(post.content) == {
        "short_description": "Vendor risk review: Acme Labs",
        "description": "Tier HIGH.",
        "urgency": "3",
        "impact": "3",
        "correlation_id": "action-1",
        "correlation_display": "countersign",
    }


def test_the_key_is_looked_up_before_creating(fake):
    """Covers: M5-REQ-03e"""
    system(fake).create_ticket(draft())
    first, second = fake.requests
    assert first.method == "GET"
    assert first.url.params["sysparm_query"] == "correlation_id=action-1^ORDERBYsys_created_on"
    assert second.method == "POST"


@pytest.mark.parametrize(
    ("state", "status"),
    [
        ("1", TicketStatus.NEW),
        ("2", TicketStatus.IN_PROGRESS),
        ("3", TicketStatus.ON_HOLD),
        ("6", TicketStatus.RESOLVED),
        ("7", TicketStatus.CLOSED),
        ("8", TicketStatus.CANCELLED),
        ("42", TicketStatus.UNKNOWN),
    ],
)
def test_states_map_to_one_status_enum(fake, state, status):
    """A state this code does not know is reported as unknown, not guessed.

    Covers: M5-REQ-01c, M5-REQ-06a
    """
    tickets = system(fake)
    ticket = tickets.create_ticket(draft())
    fake.set_state(ticket.id, state)
    assert tickets.get_ticket(ticket.id).status is status


def test_ticket_is_not_duplicated_after_an_unknown_outcome(fake):
    """The gateway times out after ServiceNow created the ticket. The
    connector finds that ticket instead of opening a second one.

    Covers: M5-REQ-03d, M5-REQ-03e, ADR-0011
    """
    fake.failures.add(504, method="POST", after_acting=True)
    ticket = system(fake).create_ticket(draft())
    assert fake.count() == 1
    assert len(posts(fake)) == 1
    assert ticket.idempotency_key == "action-1"


def test_a_lost_create_is_filed_again_once_it_is_known_to_be_missing(fake):
    """The connection drops after sending, but nothing was created: the
    lookup proves it, so filing again is safe.

    Covers: M5-REQ-03e, ADR-0011
    """
    fake.failures.add(httpx2.ReadTimeout, method="POST")
    ticket = system(fake).create_ticket(draft())
    assert fake.count() == 1
    assert len(posts(fake)) == 2
    assert ticket.status is TicketStatus.NEW


def test_two_unknown_outcomes_go_back_to_the_caller(fake):
    """Covers: M5-REQ-03d, ADR-0011"""
    fake.failures.add(502, method="POST", times=2)
    with pytest.raises(OutcomeUnknown):
        system(fake).create_ticket(draft())
    assert len(posts(fake)) == 2


def test_a_throttled_create_is_retried(fake):
    """429 means ServiceNow did not act, so repeating the create is safe.

    Covers: M5-REQ-03d
    """
    fake.failures.add(429, method="POST", retry_after="2")
    sleeps: list[float] = []
    system(fake, sleeps=sleeps).create_ticket(draft())
    assert fake.count() == 1
    assert sleeps == [2.0]


def test_a_down_instance_is_unavailable(fake):
    """Covers: M5-REQ-03a, M5-REQ-04a"""
    fake.failures.add(httpx2.ConnectError, times=10)
    with pytest.raises(ConnectorUnavailable) as caught:
        system(fake, attempts=3).create_ticket(draft())
    assert caught.value.operation == "find_ticket"
    assert fake.count() == 0


def test_a_wrong_password_is_rejected_at_once_without_echoing_it(fake):
    """Covers: M5-REQ-03c, M5-REQ-04c"""
    with pytest.raises(ConnectorRejected) as caught:
        system(fake, password="wrong-password-123").create_ticket(draft())
    assert caught.value.status == 401
    assert "User Not Authenticated" in str(caught.value)
    assert "wrong-password-123" not in str(caught.value)
    assert len(fake.requests) == 1


def test_an_id_cannot_reach_another_path(fake):
    """Covers: M5-REQ-06a"""
    with pytest.raises(ConnectorRejected) as caught:
        system(fake).get_ticket("../../../api/now/table/sys_user")
    assert caught.value.status == 404
    assert fake.requests[-1].url.raw_path.startswith(b"/api/now/table/incident/..%2F")


def test_a_reply_without_a_sys_id_is_unexpected(fake):
    """Covers: M5-REQ-04b"""

    def broken(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"result": [{"number": "INC1", "state": "1"}]})

    tickets = ServiceNowTicketSystem(http_service("servicenow", broken, base_url=fake.instance))
    with pytest.raises(UnexpectedResponse, match="sys_id"):
        tickets.create_ticket(draft())


def test_the_table_can_be_chosen(fake):
    """Covers: M5-REQ-06a"""
    tickets = ServiceNowTicketSystem(
        http_service(
            "servicenow", fake, base_url=fake.instance, auth=(fake.username, fake.password)
        ),
        table="sn_vdr_risk_request",
    )
    with pytest.raises(ConnectorRejected, match="Invalid table"):
        tickets.create_ticket(draft())
    assert fake.requests[0].url.path == "/api/now/table/sn_vdr_risk_request"
