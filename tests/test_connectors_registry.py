"""Mocks without credentials, live connectors with all of them, and an error
for anything in between (ADR-0006)."""

from __future__ import annotations

import io
import logging

import httpx2
import pytest
from fakes.graph import FakeGraph
from fakes.servicenow import FakeServiceNow

from countersign.config import CREDENTIAL_ENV_VARS, Settings
from countersign.connectors import ConnectorError, OutboundEmail, TicketDraft
from countersign.connectors.graph import GraphMailbox
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.registry import (
    GRAPH_VARS,
    SERVICENOW_VARS,
    ConfigurationError,
    build_connectors,
)
from countersign.connectors.servicenow import ServiceNowTicketSystem
from countersign.logs import configure_logging

SERVICENOW_ENV = {
    "SERVICENOW_INSTANCE_URL": "https://dev00000.service-now.com/",
    "SERVICENOW_USERNAME": "svc.countersign",
    "SERVICENOW_PASSWORD": "emulator-password-1",
}
GRAPH_ENV = {
    "GRAPH_TENANT_ID": "11111111-2222-3333-4444-555555555555",
    "GRAPH_CLIENT_ID": "66666666-7777-8888-9999-000000000000",
    "GRAPH_CLIENT_SECRET": "emulator-client-secret-1",
    "GRAPH_MAILBOX": "vendor-intake@corp.example",
}


def no_network(request: httpx2.Request) -> httpx2.Response:
    raise AssertionError(f"unexpected network call to {request.url.host}")


def set_env(monkeypatch, values: dict[str, str]) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_registry_uses_mocks_without_credentials():
    """Covers: M5-REQ-02a, ADR-0006"""
    connectors = build_connectors(Settings(), transport=httpx2.MockTransport(no_network))
    assert isinstance(connectors.mailbox, MockMailbox)
    assert isinstance(connectors.tickets, MockTicketSystem)


def test_full_configuration_builds_the_live_connectors_without_calling_out(monkeypatch):
    """Covers: M5-REQ-02b"""
    set_env(monkeypatch, {**SERVICENOW_ENV, **GRAPH_ENV})
    connectors = build_connectors(Settings(), transport=httpx2.MockTransport(no_network))
    assert isinstance(connectors.tickets, ServiceNowTicketSystem)
    assert isinstance(connectors.mailbox, GraphMailbox)


def test_each_service_is_chosen_on_its_own(monkeypatch):
    """Covers: M5-REQ-02a, M5-REQ-02b"""
    set_env(monkeypatch, SERVICENOW_ENV)
    connectors = build_connectors(Settings())
    assert isinstance(connectors.tickets, ServiceNowTicketSystem)
    assert isinstance(connectors.mailbox, MockMailbox)


@pytest.mark.parametrize(
    ("env", "left_out"),
    [(SERVICENOW_ENV, "SERVICENOW_PASSWORD"), (GRAPH_ENV, "GRAPH_MAILBOX")],
    ids=["servicenow", "graph"],
)
def test_partial_configuration_is_refused_by_name_not_value(monkeypatch, env, left_out):
    """Covers: M5-REQ-02c"""
    set_env(monkeypatch, {k: v for k, v in env.items() if k != left_out})
    with pytest.raises(ConfigurationError) as caught:
        build_connectors(Settings())
    message = str(caught.value)
    assert left_out in message
    for name, value in env.items():
        if name != left_out:
            assert value.rstrip("/") not in message


def test_a_plain_http_instance_is_refused(monkeypatch):
    """Basic authentication over http would send the password in clear.

    Covers: M5-REQ-02c
    """
    set_env(monkeypatch, {**SERVICENOW_ENV, "SERVICENOW_INSTANCE_URL": "http://dev0.example"})
    with pytest.raises(ConfigurationError, match="https"):
        build_connectors(Settings())


def test_every_connector_variable_is_a_listed_credential():
    """So the suite clears it before every test.

    Covers: M5-REQ-02d, ADR-0006
    """
    assert set(SERVICENOW_VARS) | set(GRAPH_VARS) <= set(CREDENTIAL_ENV_VARS)


def test_the_configuration_reaches_the_live_connectors(monkeypatch):
    """Built from the environment alone, each live connector authenticates
    against its emulator: the right URL, username, password and tenant.

    Covers: M5-REQ-02b, M5-REQ-06
    """
    set_env(monkeypatch, {**SERVICENOW_ENV, **GRAPH_ENV})
    servicenow, graph = FakeServiceNow(), FakeGraph()

    def route(request: httpx2.Request) -> httpx2.Response:
        return servicenow(request) if "service-now" in request.url.host else graph(request)

    connectors = build_connectors(
        Settings(), transport=httpx2.MockTransport(route), sleep=lambda s: None
    )
    ticket = connectors.tickets.create_ticket(
        TicketDraft(idempotency_key="action-1", summary="s", description="d")
    )
    connectors.mailbox.send(OutboundEmail(to=("a@vendor.example",), subject="s", body="b"))
    assert servicenow.count() == 1
    assert ticket.number.startswith("INC")
    assert len(graph.sent_bodies) == 1
    # App-only, to the configured mailbox: /me is only for a person's sign-in.
    (sent,) = [r for r in graph.requests if r.url.host == "graph.microsoft.com"]
    assert sent.url.path == f"/v1.0/users/{graph.mailbox}/sendMail"


def test_secrets_are_handed_to_the_log_redactor(monkeypatch):
    """Covers: M5-REQ-05b"""
    set_env(
        monkeypatch, {**SERVICENOW_ENV, **GRAPH_ENV, "ANTHROPIC_API_KEY": "sk-ant-test-not-real"}
    )
    secrets = Settings().secret_values()
    assert set(secrets) == {
        "sk-ant-test-not-real",
        "emulator-password-1",
        "emulator-client-secret-1",
    }
    assert not any(s in repr(Settings()) for s in secrets)


def test_no_credential_reaches_the_log(monkeypatch):
    """Both live connectors, built from the environment, run through
    throttling, timeouts and refusals with logging at DEBUG. No password,
    client secret or access token appears in any line.

    Covers: M5-REQ-05b, M5-REQ-04c
    """
    set_env(monkeypatch, {**SERVICENOW_ENV, **GRAPH_ENV})
    settings = Settings()
    servicenow, graph = FakeServiceNow(), FakeGraph()
    servicenow.failures.add(503, retry_after="1")
    servicenow.failures.add(httpx2.ReadTimeout, method="POST")
    graph.failures.add(429)
    graph.failures.add(httpx2.ConnectError)

    def route(request: httpx2.Request) -> httpx2.Response:
        return servicenow(request) if "service-now" in request.url.host else graph(request)

    logger = logging.getLogger("countersign")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    stream = io.StringIO()
    # No secrets handed to the redactor: the connectors must not log them
    # in the first place.
    configure_logging("DEBUG", stream=stream)
    try:
        connectors = build_connectors(
            settings, transport=httpx2.MockTransport(route), sleep=lambda s: None
        )
        connectors.tickets.create_ticket(
            TicketDraft(idempotency_key="action-1", summary="s", description="d")
        )
        connectors.mailbox.fetch_since(None)
        connectors.mailbox.send(OutboundEmail(to=("a@vendor.example",), subject="s", body="b"))
        with pytest.raises(ConnectorError):
            connectors.tickets.get_ticket("missing")
    finally:
        logger.handlers[:] = saved[0]
        logger.setLevel(saved[1])
        logger.propagate = saved[2]

    output = stream.getvalue()
    assert "external call" in output and "retrying" in output
    for secret in (
        "emulator-password-1",
        "emulator-client-secret-1",
        "emulated-access-token",
        "c3ZjLmNvdW50ZXJzaWduOmVtdWxhdG9yLXBhc3N3b3JkLTE",  # the Basic header value
    ):
        assert secret not in output
