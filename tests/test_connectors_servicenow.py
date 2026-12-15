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

from countersign.config import Settings
from countersign.connectors import (
    ConnectorRejected,
    ConnectorUnavailable,
    OutcomeUnknown,
    TicketDraft,
    TicketPriority,
    TicketStatus,
    UnexpectedResponse,
)
from countersign.connectors.registry import ConfigurationError, build_connectors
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


# The caller -------------------------------------------------------------------


def system_as(fake: FakeServiceNow, **kwargs) -> ServiceNowTicketSystem:
    """The connector as the registry builds it: knowing its own username."""
    return ServiceNowTicketSystem(
        http_service(
            "servicenow", fake, base_url=fake.instance, auth=(fake.username, fake.password)
        ),
        username=fake.username,
        **kwargs,
    )


def asking(email: str | None, key: str = "action-1") -> TicketDraft:
    return draft(key).model_copy(update={"requester_email": email})


def own_id(fake: FakeServiceNow) -> str:
    (sys_id,) = [u for u, row in fake.users.items() if row["user_name"] == fake.username]
    return sys_id


def caller(fake: FakeServiceNow, ticket) -> str | None:
    return fake.records[ticket.id].get("caller_id")


def user_queries(fake: FakeServiceNow) -> list[str]:
    return [
        r.url.params["sysparm_query"]
        for r in fake.requests
        if r.url.path == "/api/now/table/sys_user"
    ]


def test_the_requester_is_the_caller_when_servicenow_knows_them(fake):
    """The live run found an incident with no caller cannot be resolved in
    ServiceNow's form until a person sets one.

    Covers: M5-REQ-06a
    """
    scientist = fake.add_user("j.rivera", email="j.rivera@pharma.example")
    ticket = system_as(fake).create_ticket(asking("j.rivera@pharma.example"))
    assert caller(fake, ticket) == scientist
    assert user_queries(fake) == ["email=j.rivera@pharma.example^active=true"]


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(lambda fake: None, id="unknown"),
        pytest.param(
            lambda fake: [fake.add_user(n, email="j.rivera@pharma.example") for n in "ab"],
            id="two-users-share-the-address",
        ),
        pytest.param(
            lambda fake: fake.add_user("gone", email="j.rivera@pharma.example", active=False),
            id="inactive",
        ),
    ],
)
def test_the_integration_user_is_the_caller_when_the_requester_is_not_one_user(fake, setup):
    """Covers: M5-REQ-06a"""
    setup(fake)
    ticket = system_as(fake).create_ticket(asking("j.rivera@pharma.example"))
    assert caller(fake, ticket) == own_id(fake)


@pytest.mark.parametrize(
    "email", ["x@corp.example^active=false", "x@corp.example^ORuser_name=admin", "a b@corp.example"]
)
def test_an_address_that_could_change_the_query_is_not_searched_for(fake, email):
    """Covers: M5-REQ-06a"""
    ticket = system_as(fake).create_ticket(asking(email))
    assert user_queries(fake) == [f"user_name={fake.username}"]
    assert caller(fake, ticket) == own_id(fake)


def test_the_integration_user_is_looked_up_once(fake):
    """Covers: M5-REQ-06a"""
    tickets = system_as(fake)
    tickets.create_ticket(asking(None, key="action-1"))
    tickets.create_ticket(asking(None, key="action-2"))
    assert user_queries(fake) == [f"user_name={fake.username}"]


def test_a_ticket_already_filed_costs_no_caller_lookup(fake):
    """Covers: M5-REQ-03e"""
    tickets = system_as(fake)
    tickets.create_ticket(asking(None))
    before = len(fake.requests)
    tickets.create_ticket(asking(None))
    assert len(fake.requests) == before + 1  # the key lookup only


def test_another_table_gets_no_caller():
    """``caller_id`` is an incident field.

    Covers: M5-REQ-06a
    """
    seen: list[httpx2.Request] = []

    def any_table(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.method == "POST":
            record = {"sys_id": "abc", "number": "VRR0001", "state": "1"}
            return httpx2.Response(201, json={"result": record})
        users = [{"sys_id": "u1"}] if request.url.path.endswith("/sys_user") else []
        return httpx2.Response(200, json={"result": users})

    tickets = ServiceNowTicketSystem(
        http_service("servicenow", any_table, base_url="https://x.service-now.com"),
        table="sn_vdr_risk_request",
        username="svc.countersign",
    )
    tickets.create_ticket(asking("x@corp.example"))
    assert [r.url.path for r in seen] == ["/api/now/table/sn_vdr_risk_request"] * 2
    assert "caller_id" not in json.loads(seen[-1].content)


def test_the_registry_tells_the_connector_its_username(fake):
    """Covers: M5-REQ-06a"""
    settings = Settings(
        servicenow_instance_url=fake.instance,
        servicenow_username=fake.username,
        servicenow_password=fake.password,
    )
    tickets = build_connectors(
        settings, transport=httpx2.MockTransport(fake), sleep=lambda _: None
    ).tickets
    ticket = tickets.create_ticket(asking(None))
    assert caller(fake, ticket) == own_id(fake)


# Priority ---------------------------------------------------------------------


def levels_sent(fake: FakeServiceNow) -> tuple[str, str]:
    body = json.loads(posts(fake)[-1].content)
    return body["urgency"], body["impact"]


@pytest.mark.parametrize(
    ("priority", "levels"),
    [
        (TicketPriority.HIGH, ("2", "2")),
        (TicketPriority.MEDIUM, ("3", "2")),
        (TicketPriority.LOW, ("3", "3")),
    ],
)
def test_no_priority_is_filed_at_the_level_of_an_outage(fake, priority, levels):
    """Urgency 1 with impact 1 made a high-tier review Priority 1 - Critical
    with a one-hour SLA on the live run.

    Covers: M5-REQ-06a
    """
    system(fake).create_ticket(draft(priority=priority))
    assert levels_sent(fake) == levels


def test_a_team_can_set_its_own_levels(fake):
    """Covers: M5-REQ-06a"""
    settings = Settings(
        servicenow_instance_url=fake.instance,
        servicenow_username=fake.username,
        servicenow_password=fake.password,
        servicenow_priorities=" HIGH = 1/2 , low=3/3",
    )
    tickets = build_connectors(settings, transport=httpx2.MockTransport(fake)).tickets
    tickets.create_ticket(draft("action-1", priority=TicketPriority.HIGH))
    assert levels_sent(fake) == ("1", "2")
    tickets.create_ticket(draft("action-2", priority=TicketPriority.MEDIUM))
    assert levels_sent(fake) == ("3", "2")  # not overridden: the default


@pytest.mark.parametrize(
    "text", ["high=4/1", "urgent=1/1", "high=1", "high:1/1", "high=1/1;low=3/3"]
)
def test_a_level_setting_that_does_not_fit_stops_startup(fake, text):
    """Covers: M5-REQ-06a"""
    settings = Settings(
        servicenow_instance_url=fake.instance,
        servicenow_username=fake.username,
        servicenow_password=fake.password,
        servicenow_priorities=text,
    )
    with pytest.raises(ConfigurationError, match="COUNTERSIGN_SERVICENOW_PRIORITIES"):
        build_connectors(settings, transport=httpx2.MockTransport(fake))
