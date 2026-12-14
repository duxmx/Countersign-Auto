"""Closing a request by hand on the dashboard (M11-REQ-05)."""

from __future__ import annotations

import pytest
from fakes.web import NOW, browser, csrf_of, planned

from countersign import operations as ops
from countersign.config import Settings
from countersign.db import get_request, list_audit
from countersign.db.models import ActionStatus, RequestStatus
from countersign.web import create_app


@pytest.fixture
def app(db, tmp_path):
    return create_app(Settings(db_path=tmp_path / "countersign.db"), clock=lambda: NOW)


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


@pytest.fixture
def reviewer(app, principals):
    with browser(app, principals["reviewer"]) as client:
        yield client


def rejected_both(db, agent, principals):
    """A planned request whose email and ticket were both rejected."""
    email, ticket = planned(db, agent)
    for action in (email, ticket):
        ops.decide(
            db,
            principals["reviewer"].principal,
            action.id,
            expected_version=action.version,
            decision=ActionStatus.REJECTED,
        )
    return email.request_id


def close(client, request_id, reason="Ticket rejected; the requester withdrew.", **fields):
    data = {
        "csrf": csrf_of(client, f"/requests/{request_id}"),
        "version": str(fields.pop("version", None) or _version(client, request_id)),
        "reason": reason,
        **fields,
    }
    return client.post(f"/requests/{request_id}/closure", data=data)


def _version(client, request_id) -> int:
    page = client.get(f"/requests/{request_id}").text
    marker = 'name="version" value="'
    return int(page[page.index(marker) + len(marker) :].split('"', 1)[0])


def test_a_reviewer_closes_a_stuck_request_with_a_reason(db, agent, principals, reviewer):
    """Covers: M11-REQ-05a, M11-REQ-03b"""
    request_id = rejected_both(db, agent, principals)
    page = reviewer.get(f"/requests/{request_id}").text
    assert "Close this request by hand" in page
    response = close(reviewer, request_id)
    assert response.status_code == 303
    assert response.headers["location"] == f"/requests/{request_id}"
    assert get_request(db, request_id).status == RequestStatus.CLOSED
    page = reviewer.get(f"/requests/{request_id}").text
    assert "Close this request by hand" not in page
    assert "Ticket rejected; the requester withdrew." in page
    entry = list_audit(db, entity_type="request", entity_id=request_id)[-1]
    assert entry.actor == "reviewer-1" and entry.detail["closed_by_hand"] is True


def test_open_proposals_are_listed_instead_of_the_form(db, agent, reviewer):
    """Covers: M11-REQ-05a, M11-REQ-02b"""
    email, ticket = planned(db, agent)
    page = reviewer.get(f"/requests/{email.request_id}").text
    assert "Close this request by hand" not in page
    assert "first decide or settle" in page
    assert f'href="/actions/{email.id}"' in page and f'href="/actions/{ticket.id}"' in page


def test_posting_a_close_over_open_proposals_is_refused(db, agent, reviewer):
    """The form is not offered, but a hand-made post is refused anyway.

    Covers: M11-REQ-02b"""
    email, _ = planned(db, agent)
    version = get_request(db, email.request_id).version
    response = close(reviewer, email.request_id, version=version)
    assert response.status_code == 409
    assert "still has open proposals" in response.text
    assert get_request(db, email.request_id).status == RequestStatus.IN_REVIEW


def test_a_blank_reason_is_refused_and_says_so(db, agent, principals, reviewer):
    """Covers: M11-REQ-03a"""
    request_id = rejected_both(db, agent, principals)
    response = close(reviewer, request_id, reason="   ")
    assert response.status_code == 409
    assert "give a reason" in response.text
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


def test_an_over_long_reason_is_a_bad_request(db, agent, principals, reviewer):
    """Covers: M11-REQ-03a"""
    request_id = rejected_both(db, agent, principals)
    response = close(reviewer, request_id, reason="x" * (ops.CLOSE_REASON_MAX + 1))
    assert response.status_code == 400
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


def test_a_stale_version_is_refused_and_changes_nothing(db, agent, principals, reviewer):
    """Covers: M11-REQ-05b, M11-REQ-02d"""
    request_id = rejected_both(db, agent, principals)
    stale = get_request(db, request_id).version - 1
    response = close(reviewer, request_id, version=stale)
    assert response.status_code == 409
    assert "changed this request after you opened it" in response.text
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


def test_a_close_without_the_form_token_is_refused(db, agent, principals, reviewer):
    """Covers: M11-REQ-05b"""
    request_id = rejected_both(db, agent, principals)
    response = close(reviewer, request_id, csrf="forged")
    assert response.status_code == 403
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW


@pytest.mark.parametrize("role", ["auditor", "admin", "agent"])
def test_other_roles_see_no_form_and_are_refused(app, db, agent, principals, role):
    """Covers: M11-REQ-01a, M11-REQ-05a"""
    request_id = rejected_both(db, agent, principals)
    with browser(app, principals[role]) as client:
        assert "Close this request by hand" not in client.get(f"/requests/{request_id}").text
        version = get_request(db, request_id).version
        response = close(client, request_id, version=version)
    assert response.status_code == 403
    assert get_request(db, request_id).status == RequestStatus.IN_REVIEW
