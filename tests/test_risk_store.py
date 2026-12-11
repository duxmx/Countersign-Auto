import sqlite3

import pytest

from countersign import operations as ops
from countersign.db import NotFoundError, list_audit
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.store import latest_extraction_with_id
from countersign.risk import POLICY_VERSION, Tier
from countersign.risk.store import NotExtractedError, latest_assessment


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


@pytest.fixture
def request_id(db, agent):
    return ops.ingest(
        db,
        agent,
        source_message_id="<assess@pharma.example>",
        sender="j@pharma.example",
        subject="Assays",
        body="We'd like to onboard Acme Labs (acmelabs.example) to analyse patient samples. "
        "They host results on their SaaS portal and need read-only access to our LIMS.",
        received_at="2026-12-11T09:00:00+00:00",
    ).request.id


def test_assess_operation_stores_and_audits(db, agent, request_id):
    """Covers: M4-REQ-07, M4-REQ-07b, M4-REQ-06a"""
    ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    record = ops.assess(db, agent, request_id)
    assert record.assessment.tier is Tier.HIGH
    assert record.extraction_id == latest_extraction_with_id(db, request_id)[0]
    assert latest_assessment(db, request_id) == record
    entry = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert entry.action == "request.assessed"
    assert entry.actor == agent.name
    assert entry.detail["tier"] == "HIGH"
    assert entry.detail["policy_version"] == POLICY_VERSION
    assert entry.detail["questions"] == len(record.questionnaire.questions)


def test_assessing_before_extraction_is_refused(db, agent, request_id):
    """Covers: M4-REQ-07c"""
    with pytest.raises(NotExtractedError):
        ops.assess(db, agent, request_id)
    assert db.execute("SELECT count(*) FROM assessments").fetchone()[0] == 0


def test_assessing_a_missing_request_is_not_found(db, agent):
    """Covers: M4-REQ-07"""
    with pytest.raises(NotFoundError):
        ops.assess(db, agent, 999)


def test_reassessment_uses_the_newest_extraction(db, agent, request_id):
    """Covers: M4-REQ-07a"""
    ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    first = ops.assess(db, agent, request_id)
    ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    second = ops.assess(db, agent, request_id)
    assert second.extraction_id > first.extraction_id
    assert db.execute("SELECT count(*) FROM assessments").fetchone()[0] == 2


@pytest.mark.parametrize("sql", ["UPDATE assessments SET tier = 'LOW'", "DELETE FROM assessments"])
def test_assessments_are_insert_only(db, agent, request_id, sql):
    """Covers: M4-REQ-07a"""
    ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    ops.assess(db, agent, request_id)
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        db.execute(sql)
