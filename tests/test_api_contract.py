"""What the API serves, and the contract that describes it (M9-T05)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes.api import bearer
from fakes.web import planned
from fastapi.routing import APIRoute
from starlette.testclient import TestClient

from countersign.__main__ import main
from countersign.api import create_api
from countersign.config import Settings
from countersign.web import create_app

CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
REGENERATE = "run `python -m countersign openapi --out docs/openapi.json`"

# Reads, monitoring, the audit export and intake. Nothing that decides,
# settles or executes an action, or manages principals (ADR-0016).
PLANNED = {
    ("GET", "/health"),
    ("GET", "/monitor"),
    ("GET", "/requests"),
    ("POST", "/requests"),
    ("GET", "/requests/{request_id}"),
    ("GET", "/actions"),
    ("GET", "/actions/{action_id}"),
    ("GET", "/queue"),
    ("GET", "/audit"),
    ("GET", "/openapi.json"),
}


@pytest.fixture
def api(tmp_path):
    return create_api(Settings(db_path=tmp_path / "countersign.db"))


@pytest.fixture
def client(db, tmp_path):
    with TestClient(create_app(Settings(db_path=tmp_path / "countersign.db"))) as client:
        yield client


def test_the_api_serves_exactly_the_planned_routes(api):
    """Covers: M9-REQ-05a, ADR-0016"""
    served = {
        (method, route.path)
        for route in api.routes
        for method in (route.methods or ())
        if method != "HEAD"
    }
    assert served == PLANNED
    # One method per route, so a method added to a path is a route added.
    assert all(len(r.methods) == 1 for r in api.routes if isinstance(r, APIRoute))


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/actions/{id}/decision"),
        ("POST", "/api/v1/actions/{id}/settlement"),
        ("POST", "/api/v1/actions/{id}/execution"),
        ("POST", "/api/v1/actions/{id}/approve"),
        ("POST", "/api/v1/actions/{id}"),
        ("PUT", "/api/v1/actions/{id}"),
        ("PATCH", "/api/v1/actions/{id}"),
        ("DELETE", "/api/v1/actions/{id}"),
        ("POST", "/api/v1/principals"),
        ("POST", "/api/v1/keys"),
    ],
)
def test_no_key_can_move_an_action_through_the_api(client, db, principals, method, path):
    """A reviewer's key, the one that may decide on the dashboard, finds no
    way to decide here, and the action is untouched.

    Covers: M9-REQ-05a, ADR-0016, ADR-0001
    """
    email, _ = planned(db, principals["agent"].principal, 1)
    entries = db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    response = client.request(
        method,
        path.format(id=email.id),
        json={"decision": "approved", "expected_version": email.version, "happened": True},
        headers=bearer(principals["reviewer"]),
    )
    assert response.status_code in (404, 405)
    row = db.execute("SELECT status, version FROM proposed_actions WHERE id = ?", (email.id,))
    assert tuple(row.fetchone()) == ("pending", email.version)
    assert db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == entries


def test_the_committed_contract_is_the_one_served(api, client):
    """Covers: M9-REQ-07a"""
    committed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert api.openapi() == committed, f"docs/openapi.json is stale: {REGENERATE}"
    assert client.get("/api/v1/openapi.json").json() == committed


def test_the_command_writes_the_committed_contract(tmp_path, capsys):
    """Covers: M9-REQ-07a"""
    settings = Settings(db_path=tmp_path / "countersign.db")
    assert main(["openapi"], settings=settings) == 0
    printed = capsys.readouterr().out
    out = tmp_path / "openapi.json"
    assert main(["openapi", "--out", str(out)], settings=settings) == 0
    written = out.read_bytes()
    assert written == printed.encode("utf-8")
    assert b"\r\n" not in written
    assert json.loads(written) == json.loads(CONTRACT.read_text(encoding="utf-8"))


def test_every_endpoint_but_health_documents_the_key(api):
    """Covers: M9-REQ-01a, M9-REQ-07a"""
    contract = api.openapi()
    scheme = contract["components"]["securitySchemes"]["HTTPBearer"]
    assert (scheme["type"], scheme["scheme"]) == ("http", "bearer")
    for path, operations in contract["paths"].items():
        for method, operation in operations.items():
            if path == "/health":
                assert "security" not in operation
                assert "401" not in operation["responses"]
            else:
                assert operation["security"] == [{"HTTPBearer": []}], (method, path)
                assert "401" in operation["responses"], (method, path)


def test_errors_are_documented_as_the_problems_sent(api):
    """The contract describes the problem responses the API really sends,
    not the framework's default error shape.

    Covers: M9-REQ-06a, M9-REQ-07a
    """
    contract = api.openapi()
    assert "HTTPValidationError" not in contract["components"]["schemas"]
    for operations in contract["paths"].values():
        for operation in operations.values():
            for status, response in operation["responses"].items():
                if status[0] in "45":
                    assert list(response["content"]) == ["application/problem+json"]
    assert contract["servers"] == [{"url": "/api/v1"}]
