"""The REST API's frame: keys, errors, limits and headers (M9-T02)."""

from __future__ import annotations

import asyncio
import logging

import pytest
from fakes.web import browser, planned
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from countersign import operations as ops
from countersign.api.problems import MAX_BODY_BYTES, BodyLimit
from countersign.auth.principals import deactivate_principal, revoke_key
from countersign.config import Settings
from countersign.web import create_app

PROBLEM = "application/problem+json"


@pytest.fixture
def app(db, tmp_path):
    return create_app(Settings(db_path=tmp_path / "countersign.db"))


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


def bearer(issued) -> dict[str, str]:
    return {"Authorization": f"Bearer {issued.raw_key}"}


def assert_problem(response, status):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == status
    assert body["title"]
    assert body["detail"]
    return body


# Health -----------------------------------------------------------------------


def test_health_needs_no_key_and_says_only_ok(client):
    """Covers: M9-REQ-07c"""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_is_503_when_the_database_does_not_answer(tmp_path):
    """A missing database is reported, and not created by asking.

    Covers: M9-REQ-07c, M9-REQ-06a
    """
    missing = tmp_path / "nowhere" / "countersign.db"
    with TestClient(create_app(Settings(db_path=missing))) as client:
        assert_problem(client.get("/api/v1/health"), 503)
    assert not missing.exists()


# Keys -------------------------------------------------------------------------


def test_every_way_a_key_fails_gets_the_same_401(client, db, principals):
    """Covers: M9-REQ-01a"""
    admin = principals["admin"].principal
    revoked = principals["auditor"]
    revoke_key(db, revoked.key.id, expected_version=revoked.key.version, actor=admin.name)
    inactive = principals["reviewer"]
    deactivate_principal(
        db, inactive.principal.id, expected_version=inactive.principal.version, actor=admin.name
    )
    agent_key = principals["agent"].raw_key
    attempts = {
        "no header": {},
        "another scheme": {"Authorization": f"Basic {agent_key}"},
        "malformed": {"Authorization": "Bearer not-a-key"},
        "unknown": {"Authorization": "Bearer cs_00000000_" + "x" * 43},
        "wrong secret": {"Authorization": f"Bearer {agent_key[:-4]}AAAA"},
        "revoked": bearer(revoked),
        "inactive principal": bearer(inactive),
    }
    bodies = set()
    for name, headers in attempts.items():
        response = client.get("/api/v1/monitor", headers=headers)
        body = assert_problem(response, 401)
        assert response.headers["www-authenticate"] == "Bearer", name
        bodies.add(body["detail"])
    assert len(bodies) == 1


def test_a_key_revoked_between_requests_is_refused_on_the_next(client, db, principals):
    """Covers: M9-REQ-01b"""
    issued = principals["auditor"]
    assert client.get("/api/v1/monitor", headers=bearer(issued)).status_code == 200
    revoke_key(
        db,
        issued.key.id,
        expected_version=issued.key.version,
        actor=principals["admin"].principal.name,
    )
    assert_problem(client.get("/api/v1/monitor", headers=bearer(issued)), 401)


def test_a_dashboard_session_grants_nothing(app, principals):
    """Signed in to the dashboard in the same client, the API still wants
    a key.

    Covers: M9-REQ-01c
    """
    with browser(app, principals["reviewer"]) as signed_in:
        assert signed_in.get("/queue").status_code == 200
        assert_problem(signed_in.get("/api/v1/monitor"), 401)


# Monitoring -------------------------------------------------------------------


def test_monitor_reports_the_dashboards_counts(client, db, principals):
    """Covers: M9-REQ-02c"""
    agent = principals["agent"].principal
    planned(db, agent, 1)
    planned(db, agent, 2)
    response = client.get("/api/v1/monitor", headers=bearer(principals["auditor"]))
    assert response.status_code == 200
    counts = response.json()
    expected = ops.view_monitor(db, agent)
    assert counts["requests_by_status"] == expected.by_status
    assert counts["requests_by_status"]["in_review"] == 2
    assert counts["open_requests_by_tier"] == expected.open_by_tier
    assert counts["pending_actions"] == 4
    assert counts["oldest_pending_at"] == expected.oldest_pending_at


# Errors -----------------------------------------------------------------------


def test_an_unknown_endpoint_is_a_problem_404(client):
    """Covers: M9-REQ-06a"""
    assert_problem(client.get("/api/v1/no-such-thing"), 404)


def test_a_method_the_endpoint_does_not_take_is_405(client, principals):
    """Covers: M9-REQ-06a"""
    response = client.delete("/api/v1/monitor", headers=bearer(principals["agent"]))
    assert_problem(response, 405)
    assert response.headers["allow"] == "GET"


def test_an_unexpected_error_is_a_500_without_detail_and_is_logged(
    app, principals, monkeypatch, caplog
):
    """Covers: M9-REQ-06c"""

    def broken(*args, **kwargs):
        raise RuntimeError("internal detail: /secret/path")

    monkeypatch.setattr(ops, "view_monitor", broken)
    with (
        caplog.at_level(logging.ERROR, logger="countersign.api.app"),
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        response = client.get("/api/v1/monitor", headers=bearer(principals["agent"]))
    body = assert_problem(response, 500)
    assert "secret" not in response.text
    assert "Traceback" not in response.text
    assert "logged" in body["detail"]
    assert any(r.message == "api request failed" for r in caplog.records)


def test_no_documentation_page_is_served(client):
    """Covers: M9-REQ-07b"""
    for path in ("/api/v1/docs", "/api/v1/redoc", "/api/v1/docs/oauth2-redirect"):
        assert_problem(client.get(path), 404)


def test_api_responses_carry_the_security_headers_and_no_cors(client, principals):
    """A page on another site cannot read the API's answers.

    Covers: M9-REQ-06e
    """
    for response in (
        client.get("/api/v1/health", headers={"Origin": "https://elsewhere.example"}),
        client.get(
            "/api/v1/monitor",
            headers={**bearer(principals["agent"]), "Origin": "https://elsewhere.example"},
        ),
        client.get("/api/v1/monitor"),
        client.options("/api/v1/monitor", headers={"Origin": "https://elsewhere.example"}),
    ):
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
        assert not [h for h in response.headers if h.lower().startswith("access-control-")]


# The body limit -----------------------------------------------------------------


def _echo_app() -> BodyLimit:
    async def echo(request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(len(await request.body())))

    return BodyLimit(Starlette(routes=[Route("/", echo, methods=["POST"])]))


def test_a_body_within_the_limit_is_read_in_full():
    """Covers: M9-REQ-06d"""
    with TestClient(_echo_app()) as client:
        response = client.post("/", content=b"x" * MAX_BODY_BYTES)
    assert response.text == str(MAX_BODY_BYTES)


def test_a_declared_body_over_the_limit_is_refused_before_reading(client):
    """Covers: M9-REQ-06d"""
    response = client.post("/api/v1/monitor", content=b"x" * (MAX_BODY_BYTES + 1))
    assert_problem(response, 413)


def test_an_undeclared_body_over_the_limit_is_refused_as_it_arrives():
    """A chunked body says nothing of its length, so it is counted.

    Covers: M9-REQ-06d
    """

    def chunks():
        for _ in range(MAX_BODY_BYTES // 1024 + 1):
            yield b"x" * 1024

    with TestClient(_echo_app()) as client:
        response = client.post("/", content=chunks())
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


def test_a_content_length_that_is_not_a_number_is_refused():
    """Covers: M9-REQ-06a"""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    async def never_called(scope, receive, send):
        raise AssertionError("the app ran")

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-length", b"12abc")],
    }
    asyncio.run(BodyLimit(never_called)(scope, receive, send))
    assert sent[0]["status"] == 400
