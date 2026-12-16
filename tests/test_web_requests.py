"""Request monitoring, the request page and the audit trail (M8-REQ-04,
M8-REQ-05, M8-REQ-06c)."""

from __future__ import annotations

import re

import pytest
from fakes.web import NOW, browser, csrf_of, planned

from countersign import operations as ops
from countersign.config import Settings
from countersign.db import append_audit
from countersign.db.models import AuditEntry
from countersign.extraction.facts import VendorFacts
from countersign.web import create_app, views
from countersign.web.app import AUDIT_PAGE


@pytest.fixture
def app(db, tmp_path):
    return create_app(Settings(db_path=tmp_path / "countersign.db"), clock=lambda: NOW)


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


@pytest.fixture
def auditor(app, principals):
    with browser(app, principals["auditor"]) as client:
        yield client


def received(db, agent, n, sender="it@pharma.example"):
    return ops.ingest(
        db,
        agent,
        source_message_id=f"<recv-{n}@pharma.example>",
        sender=sender,
        subject=f"Unassessed {n}",
        body="b",
        received_at=f"2026-12-11T10:{n:02d}:00+00:00",
    ).request


def tally(page, label):
    """The count on a status tab."""
    found = re.search(rf'>{label} <span class="tab-count">(\d+)</span>', page)
    return int(found.group(1)) if found else None


# Monitoring ------------------------------------------------------------------


def test_the_counts_match_the_database(db, agent, auditor):
    """Covers: M8-REQ-04a"""
    planned(db, agent, 1)  # HIGH, in review
    planned(db, agent, 2, facts=VendorFacts(vendor_name="Fabrikam", data_categories=("public",)))
    received(db, agent, 3)  # received, not assessed
    closed = received(db, agent, 4)
    db.execute("UPDATE vendor_requests SET status = 'closed' WHERE id = ?", (closed.id,))
    page = auditor.get("/requests").text
    assert (tally(page, "Received"), tally(page, "In review"), tally(page, "Closed")) == (1, 2, 1)
    tiers = dict(
        re.findall(r'<dt><span class="tier tier-(\w+)">.*?</span></dt><dd>(\d+)</dd>', page)
    )
    assert tiers == {"critical": "0", "high": "1", "medium": "1", "low": "0", "none": "1"}
    assert '<div class="census-total"><dt>Open</dt><dd>3</dd></div>' in page
    assert "has waited" in page


def test_the_list_shows_one_status_at_a_time(db, agent, auditor):
    """Covers: M8-REQ-04a"""
    planned(db, agent, 1)
    received(db, agent, 2)
    in_review = auditor.get("/requests").text
    assert "VR-0001" in in_review and "VR-0002" not in in_review
    assert 'href="/requests?status=in_review" aria-current="page"' in in_review
    waiting = auditor.get("/requests?status=received").text
    assert "VR-0002" in waiting and "VR-0001" not in waiting
    assert "No requests are closed" in auditor.get("/requests?status=closed").text


def test_an_unknown_status_is_not_found(auditor):
    """Covers: M8-REQ-04a"""
    assert auditor.get("/requests?status=lost").status_code == 404


def test_a_listed_subject_is_marked_as_outside_text_and_escaped(db, agent, auditor):
    """Covers: M8-REQ-03b, M8-REQ-04a"""
    planned(db, agent, subject="<i>urgent</i> vendor")
    page = auditor.get("/requests").text
    assert '<span class="outside-inline">&lt;i&gt;urgent&lt;/i&gt; vendor</span>' in page


def test_synthetic_requests_are_labelled_in_the_list(db, agent, auditor):
    """Covers: M8-REQ-06c"""
    planned(db, agent, 1, sender="a@pharma.example")
    planned(db, agent, 2, sender="b@contoso.com")
    page = auditor.get("/requests").text
    assert page.count("tag-synthetic") == 1


# The request page ------------------------------------------------------------


def test_the_request_page_shows_the_request_assessment_and_actions(db, agent, auditor):
    """Covers: M8-REQ-04b"""
    email, ticket = planned(db, agent, body="Unique body 9")
    page = auditor.get(f"/requests/{email.request_id}").text
    assert "Unique body 9" in page
    assert '<p class="tier-block tier-high"><span class="grade grade-3"' in page
    assert '<strong class="tier-word">HIGH</strong><span class="tier-score">' in page
    assert f'href="/actions/{email.id}">A-{email.id:04d}' in page
    assert f'href="/actions/{ticket.id}">A-{ticket.id:04d}' in page
    assert "Synthetic sample data" in page


def test_the_request_page_shows_its_own_history_only(db, agent, auditor):
    """Covers: M8-REQ-04b"""
    email, _ = planned(db, agent, 1)
    other, _ = planned(db, agent, 2)
    page = auditor.get(f"/requests/{email.request_id}").text
    history = page[page.index('class="history"') :]
    for action in ("request.ingested", "request.extracted", "request.assessed", "action.proposed"):
        assert action in history
    assert f"A-{email.id:04d}" in history
    assert f"A-{other.id:04d}" not in history


def test_a_role_without_the_audit_trail_sees_the_request_but_not_its_history(
    app, db, agent, principals
):
    """Covers: M8-REQ-04b, M8-REQ-05a"""
    email, _ = planned(db, agent)
    with browser(app, principals["agent"]) as client:
        page = client.get(f"/requests/{email.request_id}").text
    assert "Your role cannot read the audit trail" in page
    assert "request.ingested" not in page


def test_a_missing_request_is_not_found(auditor):
    """Covers: M8-REQ-04b"""
    assert auditor.get("/requests/999").status_code == 404


# The audit trail -------------------------------------------------------------


def test_the_audit_trail_lists_newest_first(db, agent, auditor):
    """Covers: M8-REQ-05a"""
    planned(db, agent)
    page = auditor.get("/audit").text
    ids = [int(i) for i in re.findall(r'<td class="mono">(\d+)</td>', page)]
    assert ids and ids == sorted(ids, reverse=True)


@pytest.mark.parametrize("role", ["agent"])
def test_a_role_without_audit_view_is_refused(app, principals, role):
    """Covers: M8-REQ-05a"""
    with browser(app, principals[role]) as client:
        response = client.get("/audit")
        assert response.status_code == 403
        assert 'href="/audit"' not in response.text  # nor offered on the rail


@pytest.mark.parametrize("role", ["reviewer", "auditor", "admin"])
def test_roles_with_audit_view_can_read_it(app, principals, role):
    """Covers: M8-REQ-05a"""
    with browser(app, principals[role]) as client:
        assert client.get("/audit").status_code == 200


def test_the_trail_can_be_narrowed_to_one_record(db, agent, auditor):
    """Covers: M8-REQ-05a"""
    email, ticket = planned(db, agent)
    page = auditor.get(f"/audit?entity_type=action&entity_id={email.id}").text
    assert f'href="/actions/{email.id}">A-{email.id:04d}<' in page
    assert f'href="/actions/{ticket.id}">A-{ticket.id:04d}<' not in page
    assert "request.ingested" not in page


@pytest.mark.parametrize(
    ("query", "problem"),
    [
        ("entity_type=action", "Give the record&#39;s number or reference as well"),
        ("entity_id=1", "Choose the kind of record, or give a reference such as VR-0012"),
        ("entity_type=nonsense&entity_id=1", "That kind of record does not exist"),
        ("entity_id=banana", "Give a number, or a reference such as VR-0012 or A-0024"),
        ("entity_type=request&entity_id=A-0001", "A-0001 is a proposal, not a request"),
    ],
)
def test_a_filter_that_names_no_one_record_says_what_is_needed(auditor, query, problem):
    """Covers: M8-REQ-05a"""
    page = auditor.get(f"/audit?{query}").text
    assert problem in page
    assert 'class="ledger"' not in page


@pytest.mark.parametrize("number", ["A-{id:04d}", "a-{id}", " A-{id:04d} "])
def test_the_trail_can_be_narrowed_by_the_reference_as_printed(db, agent, auditor, number):
    """Covers: M8-REQ-05a"""
    email, ticket = planned(db, agent)
    page = auditor.get("/audit", params={"entity_id": number.format(id=email.id)}).text
    assert f">A-{email.id:04d}<" in page
    assert f">A-{ticket.id:04d}<" not in page


def test_the_trail_pages_without_gaps_or_repeats(db, auditor):
    """Covers: M8-REQ-05a"""
    total = AUDIT_PAGE + 5
    for i in range(total):
        append_audit(db, actor="a", action=f"test.{i}", entity_type="request", entity_id=1)
    first = auditor.get("/audit").text
    older = re.search(r'<a href="(/audit\?before=\d+)">Older entries</a>', first).group(1)
    second = auditor.get(older).text
    seen = [
        int(i) for page in (first, second) for i in re.findall(r'<td class="mono">(\d+)</td>', page)
    ]
    assert len(seen) == len(set(seen)) == total + _sign_in_entries(db)
    assert "Older entries" not in second


def _sign_in_entries(db):
    return db.execute("SELECT COUNT(*) FROM audit_log WHERE entity_type != 'request'").fetchone()[0]


def test_a_note_in_the_trail_is_escaped(app, db, agent, principals, auditor):
    """Covers: M8-REQ-03b, M8-REQ-05a"""
    email, _ = planned(db, agent)
    with browser(app, principals["reviewer"]) as reviewer:
        reviewer.post(
            f"/actions/{email.id}/decision",
            data={
                "csrf": csrf_of(reviewer),
                "version": "1",
                "decision": "rejected",
                "note": "<b>no</b>",
            },
        )
    page = auditor.get("/audit").text
    assert "note: &lt;b&gt;no&lt;/b&gt;" in page
    assert "<b>no</b>" not in page


# How an entry reads ----------------------------------------------------------


def entry(**overrides):
    values = {
        "id": 7,
        "occurred_at": "2026-12-11T09:15:00+00:00",
        "actor": "reviewer-1",
        "action": "action.approved",
        "entity_type": "action",
        "entity_id": 3,
        "detail": {"version": 2, "note": None, "reason": "fine"},
    }
    return AuditEntry(**(values | overrides))


def test_an_entry_shows_every_detail_in_order():
    """Covers: M8-REQ-05a"""
    row = views.audit_row(entry())
    assert row.detail_text == "version: 2; note: null; reason: fine"
    assert (row.entity_label, row.entity_ref, row.href) == ("Proposal", "A-0003", "/actions/3")
    assert row.when == "11 Dec 2026, 09:15 UTC"


@pytest.mark.parametrize(
    ("entity_type", "label", "ref", "href"),
    [
        ("request", "Request", "VR-0003", "/requests/3"),
        ("principal", "Principal", "3", None),
        ("web_session", "Session", "3", None),
        ("something_new", "something_new", "3", None),
    ],
)
def test_each_kind_of_record_is_named_and_linked_where_it_has_a_page(entity_type, label, ref, href):
    """Covers: M8-REQ-05a"""
    row = views.audit_row(entry(entity_type=entity_type))
    assert (row.entity_label, row.entity_ref, row.href) == (label, ref, href)


def test_detail_from_outside_the_company_is_marked():
    """Covers: M8-REQ-03b, M8-REQ-05a"""
    row = views.audit_row(
        entry(detail={"source_message_id": "<x@evil.example>", "rejected_vendor_name": None})
    )
    marks = {part.key: part.outside for part in row.detail}
    assert marks == {"source_message_id": True, "rejected_vendor_name": False}


def test_a_message_id_in_the_trail_is_marked_and_escaped(db, agent, auditor):
    """Covers: M8-REQ-03b, M8-REQ-05a"""
    planned(db, agent)
    page = auditor.get("/audit").text
    assert (
        'source_message_id: <span class="outside-inline">&lt;web-1@pharma.example&gt;</span>'
        in page
    )
