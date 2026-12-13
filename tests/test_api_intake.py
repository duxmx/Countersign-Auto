"""Taking vendor requests in over the REST API (M9-T04)."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from fakes.api import assert_problem, bearer
from starlette.testclient import TestClient

from countersign import operations as ops
from countersign.api.problems import MAX_BODY_BYTES
from countersign.config import Settings
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.web import create_app

REQUEST = {
    "source_message_id": "PORTAL-2026-0042",
    "sender": "clinops@pharma.example",
    "subject": "New eTMF vendor",
    "body": (
        "We plan to work with Contoso Clinical, an eTMF provider. They will store"
        " personal data in their cloud and need write access to our systems."
    ),
    "received_at": "2026-12-12T09:30:00+00:00",
}


@pytest.fixture
def client(db, tmp_path):
    with TestClient(create_app(Settings(db_path=tmp_path / "countersign.db"))) as client:
        yield client


@pytest.fixture
def agent(principals):
    return bearer(principals["agent"])


def count(db, table):
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_a_new_request_is_201_with_its_location(client, db, principals, agent):
    """Covers: M9-REQ-04a"""
    response = client.post("/api/v1/requests", json=REQUEST, headers=agent)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "received"
    assert created["untrusted_subject"] == REQUEST["subject"]
    location = response.headers["location"]
    assert location == f"/api/v1/requests/{created['id']}"
    stored = client.get(location, headers=bearer(principals["auditor"])).json()
    assert stored["untrusted_body"] == REQUEST["body"]
    assert stored["sender"] == REQUEST["sender"]


def test_the_same_request_again_is_200_and_writes_nothing(client, db, agent):
    """Covers: M9-REQ-04a, ADR-0002"""
    first = client.post("/api/v1/requests", json=REQUEST, headers=agent)
    requests, entries = count(db, "vendor_requests"), count(db, "audit_log")
    again = client.post("/api/v1/requests", json=REQUEST, headers=agent)
    assert again.status_code == 200
    assert again.json() == first.json()
    assert again.headers["location"] == first.headers["location"]
    assert (count(db, "vendor_requests"), count(db, "audit_log")) == (requests, entries)


def test_the_same_moment_written_in_another_zone_is_the_same_request(client, agent):
    """Covers: M9-REQ-04a, M9-REQ-04c"""
    client.post("/api/v1/requests", json=REQUEST, headers=agent)
    shifted = {**REQUEST, "received_at": "2026-12-12T04:30:00-05:00"}
    assert client.post("/api/v1/requests", json=shifted, headers=agent).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"subject": "A different vendor"},
        {"body": "Something else entirely."},
        {"sender": "someone-else@pharma.example"},
        {"received_at": "2026-12-12T09:31:00+00:00"},
    ],
)
def test_the_same_id_with_other_content_is_409_and_changes_nothing(client, db, agent, change):
    """Covers: M9-REQ-04b"""
    first = client.post("/api/v1/requests", json=REQUEST, headers=agent).json()
    entries = count(db, "audit_log")
    response = client.post("/api/v1/requests", json={**REQUEST, **change}, headers=agent)
    body = assert_problem(response, 409)
    assert body["existing"] == f"/api/v1/requests/{first['id']}"
    assert count(db, "vendor_requests") == 1
    assert count(db, "audit_log") == entries
    stored = db.execute("SELECT * FROM vendor_requests").fetchone()
    assert (stored["sender"], stored["subject"], stored["body"]) == (
        REQUEST["sender"],
        REQUEST["subject"],
        REQUEST["body"],
    )


def test_the_received_time_is_stored_in_utc(client, db, agent):
    """Covers: M9-REQ-04c"""
    local = {**REQUEST, "received_at": "2026-12-12T11:30:00+02:00"}
    client.post("/api/v1/requests", json=local, headers=agent)
    stored = db.execute("SELECT received_at FROM vendor_requests").fetchone()[0]
    assert stored == "2026-12-12T09:30:00+00:00"
    assert datetime.fromisoformat(stored) == datetime.fromisoformat(local["received_at"])


def test_a_time_without_a_zone_is_refused(client, db, agent):
    """Covers: M9-REQ-04c, M9-REQ-06b"""
    naive = {**REQUEST, "received_at": "2026-12-12T09:30:00"}
    body = assert_problem(client.post("/api/v1/requests", json=naive, headers=agent), 422)
    assert body["errors"][0]["location"] == ["body", "received_at"]
    assert count(db, "vendor_requests") == 0


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"sender": "not an address"}, "sender"),
        ({"subject": ""}, "subject"),
        ({"source_message_id": ""}, "source_message_id"),
        ({"source_message_id": "x" * 999}, "source_message_id"),
        ({"vendor_tier": "LOW"}, "vendor_tier"),
    ],
)
def test_an_intake_body_is_validated_and_nothing_is_stored(client, db, agent, change, field):
    """An extra field is refused too: a client cannot set what policy decides.

    Covers: M9-REQ-04a, M9-REQ-06b
    """
    response = client.post("/api/v1/requests", json={**REQUEST, **change}, headers=agent)
    body = assert_problem(response, 422)
    assert ["body", field] in [error["location"] for error in body["errors"]]
    assert count(db, "vendor_requests") == 0


def test_a_missing_field_is_named(client, agent):
    """Covers: M9-REQ-06b"""
    incomplete = {k: v for k, v in REQUEST.items() if k != "body"}
    body = assert_problem(client.post("/api/v1/requests", json=incomplete, headers=agent), 422)
    assert body["errors"] == [{"location": ["body", "body"], "reason": "Field required"}]


def test_the_key_is_checked_before_the_input(client):
    """Without a valid key, a caller learns nothing about what the endpoint
    accepts.

    Covers: M9-REQ-01a
    """
    for headers in ({}, {"Authorization": "Bearer cs_00000000_" + "x" * 43}):
        assert_problem(client.post("/api/v1/requests", json={"x": 1}, headers=headers), 401)
        assert_problem(client.get("/api/v1/queue?limit=0", headers=headers), 401)


def test_an_intake_body_over_the_limit_is_413_and_nothing_is_stored(client, db, agent):
    """Covers: M9-REQ-06d"""
    huge = {**REQUEST, "body": "x" * MAX_BODY_BYTES}

    def chunks():
        data = json.dumps(huge).encode()
        for i in range(0, len(data), 4096):
            yield data[i : i + 4096]

    response = client.post(
        "/api/v1/requests",
        content=chunks(),
        headers={**agent, "Content-Type": "application/json"},
    )
    assert_problem(response, 413)
    assert count(db, "vendor_requests") == 0


def test_a_request_taken_in_joins_the_same_workflow(client, db, principals, agent):
    """Extracted, assessed and planned like mail from the inbox, its two
    proposals wait in the queue for a person.

    Covers: M9-REQ-04a
    """
    created = client.post("/api/v1/requests", json=REQUEST, headers=agent).json()
    worker = principals["agent"].principal
    ops.extract(db, worker, created["id"], extractor=HeuristicExtractor())
    ops.assess(db, worker, created["id"])
    ops.plan(db, worker, created["id"])
    queue = client.get("/api/v1/queue", headers=bearer(principals["reviewer"])).json()
    assert [(a["request_id"], a["kind"]) for a in queue["actions"]] == [
        (created["id"], "send_email"),
        (created["id"], "create_ticket"),
    ]
