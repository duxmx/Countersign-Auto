"""Reading one request or one action (M7-REQ-01c), and the permission that
lets a principal serve a model (M7-REQ-02b)."""

from __future__ import annotations

import pytest

from countersign import operations as ops
from countersign.auth import ROLE_PERMISSIONS, Permission, Role
from countersign.db import NotFoundError
from countersign.db import actions as actions_module
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


def new_request(db, agent, n: int = 1) -> int:
    return ops.ingest(
        db,
        agent,
        source_message_id=f"<view-{n}@example.com>",
        sender="scientist@corp.example",
        subject="New survey tool",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
    ).request.id


def planned_request(db, agent) -> int:
    request_id = new_request(db, agent)
    facts = VendorFacts(vendor_name="Acme Labs", data_categories=("personal",))
    record_extraction(db, request_id, Extraction(facts=facts, extractor="heuristic"), actor="a")
    assess_request(db, request_id, actor="a")
    ops.plan(db, agent, request_id)
    return request_id


def test_a_request_is_read_with_what_is_known_about_it(db, agent):
    """Covers: M7-REQ-01c"""
    request_id = planned_request(db, agent)
    new_request(db, agent, 2)  # another request's actions must not appear
    detail = ops.view_request(db, agent, request_id)
    assert detail.request.id == request_id
    assert detail.extraction.facts.vendor_name == "Acme Labs"
    assert detail.assessment.request_id == request_id
    assert [a.kind for a in detail.actions] == ["send_email", "create_ticket"]
    assert {a.request_id for a in detail.actions} == {request_id}


def test_a_new_request_has_nothing_known_yet(db, agent):
    """Covers: M7-REQ-01c"""
    detail = ops.view_request(db, agent, new_request(db, agent))
    assert (detail.extraction, detail.assessment, detail.actions) == (None, None, ())


def test_an_action_is_read_by_id(db, agent):
    """Covers: M7-REQ-01c"""
    first = ops.view_request(db, agent, planned_request(db, agent)).actions[0]
    assert ops.view_action(db, agent, first.id) == first


@pytest.mark.parametrize("operation", [ops.view_request, ops.view_action])
def test_a_missing_id_is_not_found(db, agent, operation):
    """Covers: M7-REQ-01c, M7-REQ-05a"""
    with pytest.raises(NotFoundError):
        operation(db, agent, 999)


def test_actions_for_a_request_use_their_index(db):
    """Covers: M7-REQ-01c, JD-R4"""
    plan = " | ".join(
        r["detail"] for r in db.execute(f"EXPLAIN QUERY PLAN {actions_module.REQUEST_SQL}", (1,))
    )
    assert "ix_actions_request" in plan
    assert "TEMP B-TREE" not in plan


def test_only_the_agent_role_may_serve_a_model():
    """A person's role never holds it, so a person's key is never behind a
    model (ADR-0013).

    Covers: M7-REQ-02b
    """
    holders = {r for r, grants in ROLE_PERMISSIONS.items() if Permission.ASSISTANT_SERVE in grants}
    assert holders == {Role.AGENT}
    assert Permission.ACTION_DECIDE not in ROLE_PERMISSIONS[Role.AGENT]
