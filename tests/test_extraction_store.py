import sqlite3

import pytest

from countersign import operations as ops
from countersign.db import NotFoundError, list_audit
from countersign.extraction import UNKNOWN, DataCategory, VendorFacts
from countersign.extraction.facts import Extraction
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.store import latest_extraction, record_extraction


class Inventing:
    """An extractor that names a vendor the email does not mention."""

    name = "llm"

    def extract(self, email):
        return Extraction(facts=VendorFacts(vendor_name="Trusted Corp"), extractor="llm", model="m")


@pytest.fixture
def request_id(db, principals):
    return ops.ingest(
        db,
        principals["agent"].principal,
        source_message_id="<x@pharma.example>",
        sender="j@pharma.example",
        subject="Assays",
        body="We'd like to onboard Acme Labs to analyse patient samples.",
        received_at="2026-12-11T09:00:00+00:00",
    ).request.id


def test_extract_operation_stores_and_audits(db, principals, request_id):
    """Covers: M3-REQ-08, M3-REQ-08b"""
    agent = principals["agent"].principal
    record = ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    assert record.facts.vendor_name == "Acme Labs"
    assert latest_extraction(db, request_id) == record
    entry = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert entry.action == "request.extracted"
    assert entry.actor == agent.name
    assert entry.detail["extractor"] == "heuristic"


def test_operation_enforces_grounding(db, principals, request_id):
    """Covers: M3-REQ-04a, M3-REQ-08"""
    record = ops.extract(db, principals["agent"].principal, request_id, extractor=Inventing())
    assert record.facts.vendor_name == UNKNOWN
    stored = latest_extraction(db, request_id)
    assert stored.rejected_vendor_name == "Trusted Corp"
    audit = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert audit.detail["rejected_vendor_name"] == "Trusted Corp"


def test_reextracting_keeps_history_and_newest_wins(db, principals, request_id):
    """Covers: M3-REQ-08a"""
    agent = principals["agent"].principal
    ops.extract(db, agent, request_id, extractor=Inventing())
    ops.extract(db, agent, request_id, extractor=HeuristicExtractor())
    assert db.execute("SELECT count(*) FROM extractions").fetchone()[0] == 2
    assert latest_extraction(db, request_id).facts.data_categories == (DataCategory.HEALTH,)


@pytest.mark.parametrize(
    "sql", ["UPDATE extractions SET extractor = 'llm'", "DELETE FROM extractions"]
)
def test_extractions_are_insert_only(db, request_id, sql):
    """Covers: M3-REQ-08a"""
    record_extraction(
        db, request_id, Extraction(facts=VendorFacts(), extractor="heuristic"), actor="agent-1"
    )
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        db.execute(sql)


def test_no_extraction_yet(db, request_id):
    """Covers: M3-REQ-08"""
    assert latest_extraction(db, request_id) is None


def test_extracting_a_missing_request_is_not_found(db, principals):
    """Covers: M3-REQ-08"""
    with pytest.raises(NotFoundError):
        ops.extract(db, principals["agent"].principal, 999, extractor=HeuristicExtractor())
