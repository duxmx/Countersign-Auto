"""HttpService: which failures are retried, which are not, and what is logged.

The transport is scripted: each request takes the next step, which is either
a response or an exception raised as the network would raise it.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from pydantic import BaseModel

from countersign.connectors import (
    ConnectorRejected,
    ConnectorUnavailable,
    OutcomeUnknown,
    UnexpectedResponse,
)
from countersign.connectors.http import HttpService, make_client, parse_retry_after
from countersign.retry import RetryPolicy

SRC = Path(__file__).resolve().parents[1] / "src" / "countersign"


class Script:
    """A transport that plays back responses and failures in order."""

    def __init__(self, *steps) -> None:
        self.steps = list(steps)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, type) and issubclass(step, Exception):
            raise step("scripted failure", request=request)
        if isinstance(step, int):
            return httpx2.Response(step, json={})
        return step


def service(script: Script, *, attempts: int = 4) -> tuple[HttpService, list[float]]:
    sleeps: list[float] = []
    client = make_client(base_url="https://svc.example", transport=httpx2.MockTransport(script))
    svc = HttpService(
        "svc", client, RetryPolicy(attempts=attempts), sleep=sleeps.append, rand=lambda: 1.0
    )
    return svc, sleeps


def read(svc: HttpService) -> httpx2.Response:
    return svc.call("read_thing", "GET", "/thing", changes_state=False)


def change(svc: HttpService) -> httpx2.Response:
    return svc.call("make_thing", "POST", "/thing", changes_state=True, json={"a": 1})


AMBIGUOUS = [500, 502, 504, httpx2.ReadTimeout, httpx2.WriteTimeout, httpx2.RemoteProtocolError]
NOT_SENT = [httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout]


# Reads ------------------------------------------------------------------------


@pytest.mark.parametrize("failure", [*AMBIGUOUS, *NOT_SENT, 429, 503], ids=str)
def test_a_read_is_retried_on_any_transient_failure(failure):
    """Covers: M5-REQ-03a, ADR-0011"""
    script = Script(failure, failure, 200)
    svc, sleeps = service(script)
    assert read(svc).status_code == 200
    assert len(script.requests) == 3
    assert sleeps == [0.5, 1.0]


def test_attempts_run_out_as_unavailable():
    """Covers: M5-REQ-03a, M5-REQ-04a"""
    script = Script(503)
    svc, _ = service(script, attempts=3)
    with pytest.raises(ConnectorUnavailable) as caught:
        read(svc)
    assert len(script.requests) == 3
    assert caught.value.retryable
    assert caught.value.operation == "read_thing"


def test_retry_after_is_honoured_and_reported():
    """Covers: M5-REQ-03b"""
    script = Script(httpx2.Response(429, headers={"Retry-After": "7"}))
    svc, sleeps = service(script, attempts=2)
    with pytest.raises(ConnectorUnavailable) as caught:
        read(svc)
    assert sleeps == [7.0]
    assert caught.value.retry_after == 7.0


def test_a_long_retry_after_ends_the_attempts_at_once():
    """Covers: M5-REQ-03b"""
    script = Script(httpx2.Response(503, headers={"Retry-After": "3600"}))
    svc, sleeps = service(script)
    with pytest.raises(ConnectorUnavailable) as caught:
        read(svc)
    assert len(script.requests) == 1
    assert sleeps == []
    assert caught.value.retry_after == 3600.0


# Changes ----------------------------------------------------------------------


@pytest.mark.parametrize("failure", AMBIGUOUS, ids=str)
def test_a_change_is_not_repeated_after_an_ambiguous_failure(failure):
    """The service may already have acted, so one attempt only.

    Covers: M5-REQ-03d, ADR-0011
    """
    script = Script(failure, 200)
    svc, sleeps = service(script)
    with pytest.raises(OutcomeUnknown) as caught:
        change(svc)
    assert len(script.requests) == 1
    assert sleeps == []
    assert not caught.value.retryable


@pytest.mark.parametrize("failure", [*NOT_SENT, 429, 503], ids=str)
def test_a_change_is_retried_when_it_certainly_was_not_acted_on(failure):
    """Covers: M5-REQ-03d, ADR-0011"""
    script = Script(failure, 201)
    svc, _ = service(script)
    assert change(svc).status_code == 201
    assert len(script.requests) == 2


def test_every_call_must_say_whether_it_changes_state():
    """No default, so a new call cannot silently get the read rule.

    Covers: M5-REQ-03d, ADR-0011
    """
    svc, _ = service(Script(200))
    with pytest.raises(TypeError):
        svc.call("op", "GET", "/thing")  # type: ignore[call-arg]


# Refusals and odd answers -----------------------------------------------------


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (
            {"error": {"message": "User Not Authenticated", "detail": "x"}, "status": "failure"},
            "User Not Authenticated: x",
        ),
        (
            {
                "error": {
                    "message": "Operation Failed",
                    "detail": "Data Policy Exception: \n\tThe following fields are mandatory: X",
                },
                "status": "failure",
            },
            "Operation Failed: Data Policy Exception: The following fields are mandatory: X",
        ),
        (
            {"error": {"message": "No Record found", "detail": None}, "status": "failure"},
            "No Record found",
        ),
        (
            {"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}},
            "Access is denied.",
        ),
        (
            {"error": "invalid_client", "error_description": "AADSTS7000215: bad secret"},
            "AADSTS7000215: bad secret",
        ),
        ({"something": "else"}, "Forbidden"),
    ],
    ids=[
        "servicenow",
        "servicenow-data-policy",
        "servicenow-no-detail",
        "graph",
        "identity-platform",
        "unknown-shape",
    ],
)
def test_a_refusal_fails_at_once_with_the_services_reason(body, detail):
    """Covers: M5-REQ-03c, M5-REQ-04a"""
    script = Script(httpx2.Response(403, json=body))
    svc, _ = service(script)
    with pytest.raises(ConnectorRejected) as caught:
        change(svc)
    assert len(script.requests) == 1
    assert caught.value.status == 403
    assert caught.value.detail == f"HTTP 403: {detail}"


def test_a_redirect_is_not_followed():
    """Following it could send a credential to another host.

    Covers: M5-REQ-04b
    """
    script = Script(httpx2.Response(302, headers={"Location": "https://elsewhere.example/"}))
    svc, _ = service(script)
    with pytest.raises(UnexpectedResponse):
        read(svc)
    assert len(script.requests) == 1


class Thing(BaseModel):
    id: str
    count: int


def test_a_body_that_is_not_json_is_an_unexpected_response():
    """Covers: M5-REQ-04b"""
    svc, _ = service(Script(httpx2.Response(200, text="<html>login</html>")))
    with pytest.raises(UnexpectedResponse, match="not JSON"):
        svc.json(read(svc), "read_thing")


def test_a_body_of_the_wrong_shape_names_the_field():
    """Covers: M5-REQ-04b"""
    svc, _ = service(Script(200))
    with pytest.raises(UnexpectedResponse, match="count"):
        svc.parse(Thing, {"id": "a", "count": "many"}, "read_thing")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("12", 12.0),
        ("Fri, 11 Dec 2026 09:00:30 GMT", 30.0),
        ("Fri, 11 Dec 2026 08:59:00 GMT", 0.0),
        ("soon", None),
    ],
)
def test_retry_after_in_either_form(value, expected):
    """Covers: M5-REQ-03b"""
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    assert parse_retry_after(value, now=now) == expected


# Logging ----------------------------------------------------------------------


def test_each_attempt_is_logged_without_url_headers_or_body(caplog):
    """Covers: M5-REQ-05b, M5-REQ-05c"""
    script = Script(502, 200)
    svc, _ = service(script)
    with caplog.at_level("INFO", logger="countersign.connectors"):
        svc.call(
            "read_thing",
            "GET",
            "/users/person@corp.example/thing",
            changes_state=False,
            params={"q": "query-value-1234"},
            headers={"Authorization": "Bearer token-value-5678"},
        )
    lines = [r for r in caplog.records if r.getMessage() == "external call"]
    assert [(r.attempt, r.status, r.outcome) for r in lines] == [(1, 502, "retry"), (2, 200, "ok")]
    for r in lines:
        assert (r.service, r.operation, r.method) == ("svc", "read_thing", "GET")
        assert r.duration_ms >= 0
    for leaked in ("token-value-5678", "query-value-1234", "person@corp.example"):
        assert leaked not in caplog.text
        assert all(leaked not in str(vars(r)) for r in caplog.records)


def test_the_client_ignores_proxy_and_netrc_settings_from_the_environment():
    """Only listed variables may change what a connector does.

    Covers: M5-REQ-02d, ADR-0006
    """
    client = make_client()
    assert client.trust_env is False
    assert client.follow_redirects is False


# The single send point --------------------------------------------------------

HTTP_LIBRARIES = {
    "httpx",
    "httpx2",
    "requests",
    "urllib3",
    "aiohttp",
    "http.client",
    "urllib.request",
}


def http_imports(source: str) -> list[str]:
    """HTTP libraries imported by ``source``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        else:
            continue
        found += [n for n in names if n in HTTP_LIBRARIES or n.split(".")[0] in HTTP_LIBRARIES]
    return found


def test_only_the_http_module_can_send_a_request():
    """A connector cannot reach the network except through HttpService, so
    it cannot skip the retry rule.

    Covers: M5-REQ-03f, ADR-0011
    """
    offenders = [
        f"{path.relative_to(SRC)}: {name}"
        for path in SRC.rglob("*.py")
        if path.relative_to(SRC).as_posix() != "connectors/http.py"
        for name in http_imports(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx2",
        "from httpx2 import Client",
        "import urllib.request",
        "from http.client import HTTPSConnection",
        "import requests",
    ],
)
def test_the_scan_catches_an_http_import(source):
    """Control for the scan above."""
    assert http_imports(source)


def test_the_scan_ignores_unrelated_imports():
    """Control: ``urllib.parse`` and ``http.HTTPStatus`` send nothing."""
    assert http_imports("import urllib.parse\nfrom http import HTTPStatus\nimport json") == []
