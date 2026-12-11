import sqlite3

import pytest

from countersign.db import (
    ConflictError,
    NotFoundError,
    RequestStatus,
    get_request,
    ingest_request,
    list_audit,
    set_request_status,
)
from countersign.db import requests as requests_module


def _ingest(db, message_id="<msg-1@example.com>"):
    return ingest_request(
        db,
        source_message_id=message_id,
        sender="scientist@example.com",
        subject="New CRO for assay work",
        body="We would like to onboard Acme Labs.",
        received_at="2026-12-11T09:00:00+00:00",
        actor="ingestion",
    )


def test_new_message_is_stored_and_audited(db):
    """Covers: M1-REQ-02, M1-REQ-04c"""
    result = _ingest(db)
    assert result.created
    assert result.request.status is RequestStatus.RECEIVED
    assert result.request.version == 1
    audit = list_audit(db, entity_type="request", entity_id=result.request.id)
    assert [e.action for e in audit] == ["request.ingested"]
    assert audit[0].actor == "ingestion"


def test_duplicate_source_message_is_ignored(db):
    """Polling delivers a message twice: one request, one audit entry.

    Covers: M1-REQ-02b, ADR-0002
    """
    first = _ingest(db)
    second = _ingest(db)
    assert not second.created
    assert second.request == first.request
    assert db.execute("SELECT count(*) FROM vendor_requests").fetchone()[0] == 1
    assert len(list_audit(db)) == 1


def test_unique_constraint_holds_for_raw_sql(db):
    """Code that skips ingest_request still cannot duplicate a message.

    Covers: M1-REQ-02a, ADR-0002
    """
    _ingest(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        db.execute(
            "INSERT INTO vendor_requests (source_message_id, sender, subject, body,"
            " received_at, created_at, updated_at)"
            " VALUES ('<msg-1@example.com>', 's', 's', 'b', 't', 't', 't')"
        )


def test_status_change_increments_version_and_is_audited(db):
    """Covers: M1-REQ-03c, M1-REQ-04c"""
    request = _ingest(db).request
    updated = set_request_status(
        db, request.id, expected_version=1, status=RequestStatus.IN_REVIEW, actor="reviewer"
    )
    assert updated.status is RequestStatus.IN_REVIEW
    assert updated.version == 2
    assert get_request(db, request.id) == updated
    actions = [e.action for e in list_audit(db, entity_type="request", entity_id=request.id)]
    assert actions == ["request.ingested", "request.status_changed"]


def test_stale_status_change_is_a_conflict(db):
    """A reviewer acting on an old read changes nothing.

    Covers: M1-REQ-03a, ADR-0003
    """
    request = _ingest(db).request
    set_request_status(
        db, request.id, expected_version=1, status=RequestStatus.IN_REVIEW, actor="reviewer-a"
    )
    with pytest.raises(ConflictError) as caught:
        set_request_status(
            db, request.id, expected_version=1, status=RequestStatus.CLOSED, actor="reviewer-b"
        )
    assert caught.value.current_version == 2
    assert get_request(db, request.id).status is RequestStatus.IN_REVIEW
    assert len(list_audit(db, entity_type="request", entity_id=request.id)) == 2


def test_update_of_missing_row_is_not_found(db):
    """Missing and stale are different failures, so callers can say which.

    Covers: M1-REQ-03e
    """
    with pytest.raises(NotFoundError):
        set_request_status(
            db, 999, expected_version=1, status=RequestStatus.CLOSED, actor="reviewer"
        )
    with pytest.raises(NotFoundError):
        get_request(db, 999)


def test_unknown_status_is_refused_before_the_database(db):
    """Covers: M1-REQ-03a"""
    request = _ingest(db).request
    with pytest.raises(ValueError):
        set_request_status(db, request.id, expected_version=1, status="archived", actor="r")


def _broken_audit(*args, **kwargs):
    raise sqlite3.OperationalError("audit write failed")


def test_failed_audit_write_rolls_back_the_change(db, monkeypatch):
    """No state change is ever recorded without its audit entry.

    Covers: M1-REQ-04d, ADR-0004
    """
    request = _ingest(db).request
    monkeypatch.setattr(requests_module, "append_audit", _broken_audit)
    with pytest.raises(sqlite3.OperationalError):
        set_request_status(
            db, request.id, expected_version=1, status=RequestStatus.CLOSED, actor="reviewer"
        )
    assert get_request(db, request.id).version == 1
    with pytest.raises(sqlite3.OperationalError):
        _ingest(db, message_id="<msg-2@example.com>")
    assert db.execute("SELECT count(*) FROM vendor_requests").fetchone()[0] == 1
