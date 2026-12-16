"""The dashboard's key sign-in throttles wrong guesses (M15, ADR-0023)."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from countersign.auth.throttle import GuessLimit
from countersign.config import Settings
from countersign.web import create_app
from countersign.web.app import COOKIE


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
    with TestClient(app, follow_redirects=False) as client:
        yield client


def sign_in(client, key: str):
    return client.post("/sign-in", data={"key": key})


def wrong(issued) -> str:
    return issued.raw_key[:-4] + ("AAAA" if not issued.raw_key.endswith("AAAA") else "BBBB")


def test_the_eleventh_wrong_key_gets_the_page_with_a_429(client, db, principals):
    """Covers: M15-REQ-02a, M15-REQ-02d"""
    reviewer = principals["reviewer"]
    for _ in range(10):
        response = sign_in(client, wrong(reviewer))
        assert response.status_code == 401
        assert "That key was not accepted" in response.text
    response = sign_in(client, wrong(reviewer))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"
    assert "Too many wrong keys. Wait a minute and try again." in response.text
    assert "That key was not accepted" not in response.text
    assert "set-cookie" not in response.headers
    assert reviewer.key.prefix not in response.text


def test_the_right_key_starts_no_session_until_the_window_passes(client, db, principals, clock):
    """Covers: M15-REQ-02b"""
    reviewer = principals["reviewer"]
    for _ in range(10):
        sign_in(client, wrong(reviewer))
    assert sign_in(client, reviewer.raw_key).status_code == 429
    assert db.execute("SELECT count(*) FROM web_sessions").fetchone()[0] == 0
    clock.now += 60
    response = sign_in(client, reviewer.raw_key)
    assert response.status_code == 303
    assert f"{COOKIE}=" in response.headers["set-cookie"]


def test_someone_already_signed_in_is_not_affected(client, principals):
    """A session is not a guess: the throttle is on presenting a key.

    Covers: M15-REQ-02c"""
    reviewer = principals["reviewer"]
    assert sign_in(client, reviewer.raw_key).status_code == 303
    cookie = client.cookies.get(COOKIE)
    client.cookies.clear()
    for _ in range(12):
        sign_in(client, wrong(reviewer))
    client.cookies.set(COOKIE, cookie)
    assert client.get("/queue").status_code == 200


def test_another_persons_key_still_signs_in(client, principals):
    """Covers: M15-REQ-02c"""
    for _ in range(12):
        sign_in(client, wrong(principals["reviewer"]))
    assert sign_in(client, principals["auditor"].raw_key).status_code == 303


def test_the_dashboard_and_the_api_share_one_budget(client, principals):
    """Five wrong at each door is ten at the key.

    Covers: M15-REQ-01a, M15-REQ-03a"""
    auditor = principals["auditor"]
    headers = {"Authorization": f"Bearer {wrong(auditor)}"}
    for _ in range(5):
        assert sign_in(client, wrong(auditor)).status_code == 401
        assert client.get("/api/v1/monitor", headers=headers).status_code == 401
    assert sign_in(client, auditor.raw_key).status_code == 429
    good = {"Authorization": f"Bearer {auditor.raw_key}"}
    assert client.get("/api/v1/monitor", headers=good).status_code == 429


def test_a_malformed_key_is_never_throttled(client):
    """Covers: M15-REQ-01c"""
    for _ in range(25):
        assert sign_in(client, "not a key").status_code == 401
