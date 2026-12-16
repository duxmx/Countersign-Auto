"""The REST API throttles wrong guesses at a key (M15, ADR-0023)."""

from __future__ import annotations

import pytest
from fakes.api import assert_problem, bearer
from starlette.testclient import TestClient

from countersign.auth.throttle import GuessLimit
from countersign.config import Settings
from countersign.web import create_app


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def client(db, tmp_path, clock):
    app = create_app(
        Settings(db_path=tmp_path / "countersign.db"), guess_limit=GuessLimit(clock=clock)
    )
    with TestClient(app) as client:
        yield client


def monitor(client, key: str):
    return client.get("/api/v1/monitor", headers={"Authorization": f"Bearer {key}"})


def wrong(issued) -> str:
    return issued.raw_key[:-4] + ("AAAA" if not issued.raw_key.endswith("AAAA") else "BBBB")


def test_the_eleventh_wrong_key_gets_a_429_problem_with_retry_after(client, principals):
    """Covers: M15-REQ-02a, M15-REQ-02d"""
    auditor = principals["auditor"]
    for _ in range(10):
        assert_problem(monitor(client, wrong(auditor)), 401)
    response = monitor(client, wrong(auditor))
    body = assert_problem(response, 429)
    assert response.headers["retry-after"] == "60"
    assert "Retry-After" in body["detail"]
    assert auditor.key.prefix not in response.text


def test_the_right_key_waits_too_and_works_again_after_the_window(client, principals, clock):
    """Covers: M15-REQ-02a, M15-REQ-02b"""
    auditor = principals["auditor"]
    assert monitor(client, auditor.raw_key).status_code == 200
    for _ in range(10):
        monitor(client, wrong(auditor))
    assert_problem(monitor(client, auditor.raw_key), 429)
    clock.now += 60
    assert monitor(client, auditor.raw_key).status_code == 200


def test_one_key_under_attack_does_not_stop_another(client, principals):
    """Everything is on loopback, so a budget per address would stop the
    agent because of someone else's wrong keys. A budget per prefix does not.

    Covers: M15-REQ-02c"""
    for _ in range(25):
        monitor(client, wrong(principals["auditor"]))
    assert monitor(client, principals["reviewer"].raw_key).status_code == 200
    assert client.get("/api/v1/monitor", headers=bearer(principals["admin"])).status_code == 200


def test_an_invented_key_is_throttled_with_the_same_answer_as_a_real_one(client, principals):
    """Covers: M15-REQ-01b, ADR-0010"""
    invented = "cs_00000000_" + "x" * 43
    answers = []
    for key in (invented, wrong(principals["auditor"])):
        for _ in range(10):
            assert_problem(monitor(client, key), 401)
        response = monitor(client, key)
        answers.append((response.status_code, response.json(), response.headers["retry-after"]))
    assert answers[0] == answers[1]


def test_no_key_and_malformed_keys_are_never_throttled(client):
    """They can never be right, so they stay a 401 however many arrive.

    Covers: M15-REQ-01c"""
    for _ in range(25):
        assert_problem(client.get("/api/v1/monitor"), 401)
        assert_problem(monitor(client, "not-a-key"), 401)


def test_health_needs_no_key_and_is_never_throttled(client, principals):
    """Covers: M15-REQ-02c"""
    for _ in range(15):
        monitor(client, wrong(principals["auditor"]))
    assert client.get("/api/v1/health").status_code == 200
