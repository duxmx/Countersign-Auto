"""Request monitoring counts (M8-REQ-04a)."""

from __future__ import annotations

from countersign import operations as ops
from countersign.db import monitor as monitor_module
from countersign.db.models import RequestStatus
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request


def ingest(db, agent, n: int) -> int:
    return ops.ingest(
        db,
        agent,
        source_message_id=f"<mon-{n}@example.com>",
        sender="s@corp.example",
        subject="s",
        body="b",
        received_at=f"2026-12-12T09:0{n}:00+00:00",
    ).request.id


def test_counts_by_status_and_open_requests_by_tier(db, principals):
    """Covers: M8-REQ-04a"""
    agent = principals["agent"].principal
    planned = ingest(db, agent, 1)
    facts = VendorFacts(vendor_name="Acme Labs", data_categories=("health",), system_access="write")
    record_extraction(db, planned, Extraction(facts=facts, extractor="heuristic"), actor="a")
    assess_request(db, planned, actor="a")
    first_email, _ = ops.plan(db, agent, planned)
    ingest(db, agent, 2)  # received, not assessed
    closed = ingest(db, agent, 3)
    db.execute("UPDATE vendor_requests SET status = 'closed' WHERE id = ?", (closed,))

    seen = ops.view_monitor(db, agent)
    assert seen.by_status == {"received": 1, "in_review": 1, "closed": 1}
    assert seen.open_by_tier == {"CRITICAL": 1, "NOT ASSESSED": 1}
    assert seen.oldest_pending_at == first_email.created_at
    assert seen.pending_actions == 2


def test_an_empty_database_counts_zero_everywhere(db, principals):
    """Covers: M8-REQ-04a"""
    seen = ops.view_monitor(db, principals["auditor"].principal)
    assert seen.by_status == {s.value: 0 for s in RequestStatus}
    assert seen.open_by_tier == {}
    assert seen.oldest_pending_at is None
    assert seen.pending_actions == 0


def test_the_counts_use_their_indexes(db):
    """Covers: M8-REQ-04a, JD-R4"""

    def plan(sql, params=()):
        return " | ".join(r["detail"] for r in db.execute(f"EXPLAIN QUERY PLAN {sql}", params))

    assert "ix_requests_status" in plan(monitor_module.STATUS_COUNTS_SQL)
    assert "ix_actions_queue" in plan(monitor_module.OLDEST_PENDING_SQL)
    assert "ix_actions_queue" in plan(monitor_module.PENDING_COUNT_SQL)
    tiers = plan(monitor_module.OPEN_TIERS_SQL, monitor_module.OPEN)
    assert "ix_requests_status" in tiers and "ix_assessments_request" in tiers
