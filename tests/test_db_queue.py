from countersign.db import (
    ActionStatus,
    decide_action,
    ingest_request,
    list_pending_actions,
    propose_action,
)
from countersign.db.actions import QUEUE_SQL


def _request(db):
    return ingest_request(
        db,
        source_message_id="<queue@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="ingestion",
    ).request.id


def test_queue_lists_pending_oldest_first(db):
    """Covers: M1-REQ-05a"""
    request_id = _request(db)
    first, second, third = (
        propose_action(db, request_id=request_id, kind=k, payload={}, proposed_by="agent")
        for k in ("a", "b", "c")
    )
    decide_action(
        db, second.id, expected_version=1, decision=ActionStatus.APPROVED, decided_by="reviewer"
    )
    assert [a.id for a in list_pending_actions(db)] == [first.id, third.id]


def test_queue_breaks_timestamp_ties_by_id(db):
    """Two proposals in the same microsecond still have a stable order.

    Covers: M1-REQ-05a
    """
    request_id = _request(db)
    for _ in range(3):
        db.execute(
            "INSERT INTO proposed_actions (request_id, kind, payload, proposed_by,"
            " created_at, updated_at) VALUES (?, 'k', '{}', 'agent', 'same', 'same')",
            (request_id,),
        )
    ids = [a.id for a in list_pending_actions(db)]
    assert ids == sorted(ids)


def test_queue_respects_limit(db):
    """Covers: M1-REQ-05a"""
    request_id = _request(db)
    for _ in range(3):
        propose_action(db, request_id=request_id, kind="k", payload={}, proposed_by="agent")
    assert len(list_pending_actions(db, limit=2)) == 2


def _plan(db):
    rows = db.execute(f"EXPLAIN QUERY PLAN {QUEUE_SQL}", (10,))
    return " | ".join(row["detail"] for row in rows)


def test_queue_query_uses_index_without_sort(db):
    """The queue is served by its index: no table scan, no temporary sort.

    Covers: M1-REQ-05b, JD-R4
    """
    request_id = _request(db)
    for _ in range(50):
        propose_action(db, request_id=request_id, kind="k", payload={}, proposed_by="agent")
    db.execute("ANALYZE")
    plan = _plan(db)
    assert "USING INDEX ix_actions_queue" in plan or "USING COVERING INDEX ix_actions_queue" in plan
    assert "SCAN proposed_actions" not in plan
    assert "TEMP B-TREE" not in plan


def test_queue_plan_check_fails_without_the_index(db):
    """Control: without the index the same query scans and sorts, so the
    test above is measuring the index and not a planner quirk.

    Covers: M1-REQ-05b
    """
    db.execute("DROP INDEX ix_actions_queue")
    plan = _plan(db)
    assert "ix_actions_queue" not in plan
    assert "TEMP B-TREE" in plan
