"""Driving the dashboard in tests: a signed-in browser and a request taken
as far as the agent takes it."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from starlette.testclient import TestClient

from countersign import operations as ops
from countersign.db import actions as db_actions
from countersign.db.models import ActionStatus
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request

CSRF = re.compile(r'name="csrf" value="([^"]+)"')
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

CONTOSO = VendorFacts(
    vendor_name="Contoso Clinical",
    service_summary="eTMF provider",
    data_categories=("personal",),
    system_access="write",
    hosting="vendor_cloud",
)


def browser(app, issued) -> TestClient:
    """A client signed in with ``issued``'s key. Use it as a context manager."""
    client = TestClient(app, follow_redirects=False)
    response = client.post("/sign-in", data={"key": issued.raw_key})
    assert response.status_code == 303, response.text
    return client


def csrf_of(client, path="/queue") -> str:
    return CSRF.search(client.get(path).text).group(1)


def planned(
    db,
    agent,
    n=1,
    *,
    facts=CONTOSO,
    sender="clinops@pharma.example",
    subject="eTMF provider",
    body="We plan to work with Contoso Clinical.",
):
    """A request taken as far as the agent takes it: two pending proposals."""
    request_id = ops.ingest(
        db,
        agent,
        source_message_id=f"<web-{n}@pharma.example>",
        sender=sender,
        subject=subject,
        body=body,
        received_at=f"2026-12-11T09:{n:02d}:00+00:00",
    ).request.id
    record_extraction(db, request_id, Extraction(facts=facts, extractor="heuristic"), actor="a")
    assess_request(db, request_id, actor="a")
    return ops.plan(db, agent, request_id)


def to_unknown(db, action, detail="the mail server timed out"):
    """Approve, claim and lose track of an action, as a timeout would."""
    approved = db_actions.decide_action(
        db,
        action.id,
        expected_version=action.version,
        decision=ActionStatus.APPROVED,
        decided_by="reviewer-1",
    )
    claimed = db_actions.claim_action(
        db, action.id, expected_version=approved.version, actor="agent-1"
    )
    return db_actions.finish_action(
        db,
        action.id,
        expected_version=claimed.version,
        outcome=db_actions.Outcome.UNKNOWN,
        actor="agent-1",
        detail=detail,
    )


def status_of(db, action_id):
    return db_actions.get_action(db, action_id).status
