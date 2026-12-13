"""The approval queue and the decision screen (M8-REQ-02, M8-REQ-03)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from countersign import operations as ops
from countersign.auth import Role
from countersign.auth.principals import create_principal, issue_key
from countersign.config import Settings
from countersign.db import actions as db_actions
from countersign.db import list_audit
from countersign.db.models import ActionStatus
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.store import record_extraction
from countersign.risk.store import assess_request
from countersign.web import create_app
from countersign.web.app import NOTE_MAX

CSRF = re.compile(r'name="csrf" value="([^"]+)"')
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

CONTOSO = VendorFacts(
    vendor_name="Contoso Clinical",
    service_summary="eTMF provider",
    data_categories=("personal",),
    system_access="write",
    hosting="vendor_cloud",
)


@pytest.fixture
def app(db, tmp_path):
    return create_app(Settings(db_path=tmp_path / "countersign.db"), clock=lambda: NOW)


@pytest.fixture
def agent(principals):
    return principals["agent"].principal


def browser(app, issued):
    client = TestClient(app, follow_redirects=False)
    response = client.post("/sign-in", data={"key": issued.raw_key})
    assert response.status_code == 303, response.text
    return client


@pytest.fixture
def reviewer(app, principals):
    with browser(app, principals["reviewer"]) as client:
        yield client


def csrf_of(client, path="/queue"):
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


# The queue -------------------------------------------------------------------


def test_the_queue_lists_pending_proposals_oldest_first(db, agent, reviewer):
    """Covers: M8-REQ-02a"""
    first_email, first_ticket = planned(db, agent, 1)
    later = VendorFacts(vendor_name="Fabrikam Assay", data_categories=("internal",))
    later_email, _ = planned(db, agent, 2, facts=later)
    page = reviewer.get("/queue").text
    order = [page.index(f"A-{a.id:04d}") for a in (first_email, first_ticket, later_email)]
    assert order == sorted(order)
    assert "4 proposals waiting for a decision, oldest first" in page


def test_each_queue_row_shows_vendor_kind_tier_and_age(db, agent, reviewer):
    """Covers: M8-REQ-02a"""
    planned(db, agent)
    page = reviewer.get("/queue").text
    assert "Contoso Clinical" in page
    assert "Questionnaire email" in page and "Review ticket" in page
    assert 'class="tier-badge tier-high">HIGH<' in page
    # Proposed when the test ran, read by a clock fixed before then.
    assert "under a minute" in page or " h " in page or "days" in page


def test_the_queue_counts_on_the_rail(db, agent, reviewer):
    """Covers: M8-REQ-02a"""
    planned(db, agent)
    assert '<span class="rail-count"><span class="visually-hidden">, </span>2<' in (
        reviewer.get("/queue").text
    )


def test_an_empty_queue_says_so(reviewer):
    """Covers: M8-REQ-02a"""
    page = reviewer.get("/queue").text
    assert "Nothing is waiting" in page
    assert "Outcome unknown" not in page


def test_unknown_outcomes_are_listed_apart_from_pending_ones(db, agent, reviewer):
    """Covers: M8-REQ-02a, ADR-0012"""
    email, ticket = planned(db, agent)
    to_unknown(db, email)
    page = reviewer.get("/queue").text
    assert "Outcome unknown" in page
    pending, unknown = page.split("Outcome unknown", 1)
    assert f"A-{ticket.id:04d}" in pending and f"A-{email.id:04d}" not in pending
    assert f"A-{email.id:04d}" in unknown
    assert "the mail server timed out" in unknown


def test_requests_from_the_example_domain_are_labelled_synthetic(db, agent, reviewer):
    """Covers: M8-REQ-06c"""
    planned(db, agent, 1, sender="clinops@pharma.example")
    page = reviewer.get("/queue").text
    assert page.count("tag-synthetic") == 2  # both proposals of the sample request


def test_a_request_from_a_real_domain_is_not_labelled_synthetic(db, agent, reviewer):
    """Covers: M8-REQ-06c"""
    email, _ = planned(db, agent, 1, sender="clinops@contoso.com")
    assert "tag-synthetic" not in reviewer.get("/queue").text
    assert "Synthetic" not in reviewer.get(f"/actions/{email.id}").text


# The decision screen: what it shows, in what order --------------------------


def test_the_screen_shows_everything_before_the_controls(db, agent, reviewer):
    """Covers: M8-REQ-03a"""
    email, _ = planned(db, agent, body="They need write access to upload documents.")
    page = reviewer.get(f"/actions/{email.id}").text
    payload = ops.view_action(db, agent, email.id).payload
    in_order = [
        "They need write access to upload documents.",  # the request as received
        "<dd>Contoso Clinical</dd>",  # facts
        "Write access to our systems",  # a signal
        "+20",  # with its points
        payload["to"][0],  # the recipient
        payload["subject"],
        payload["body"].splitlines()[0],
        'value="approved"',  # and only then, the control
    ]
    # Each item is found after the one before it, starting at the halves.
    at = page.index('class="halves"')
    for text in in_order:
        at = page.index(text, at)
    assert page.count('value="approved"') == 1


def test_every_signal_shows_its_points_and_they_add_up(db, agent, reviewer):
    """Covers: M8-REQ-03a"""
    email, _ = planned(db, agent)
    page = reviewer.get(f"/actions/{email.id}").text
    points = [int(p) for p in re.findall(r'class="signal-points">\+(\d+)<', page)]
    score = int(re.search(r"<span>score (\d+)</span>", page).group(1))
    assert points and sum(points) == score
    assert "Personal data" in page
    assert "Runs in the vendor&#39;s cloud" in page


def test_missing_facts_are_marked_not_stated(db, agent, reviewer):
    """Covers: M8-REQ-03a, ADR-0007"""
    email, _ = planned(db, agent)  # no website in CONTOSO
    page = reviewer.get(f"/actions/{email.id}").text
    website = re.search(
        r'<div class="fact fact-missing">\s*<dt>Website</dt>\s*<dd>(.*?)</dd>', page
    )
    assert website and website.group(1) == "Not stated"
    assert "1 field not stated: website" in page


def test_unknown_facts_say_what_they_were_scored_as(db, agent, reviewer):
    """Covers: M8-REQ-03a, ADR-0007"""
    email, _ = planned(db, agent, facts=VendorFacts(vendor_name="Northwind"))
    page = reviewer.get(f"/actions/{email.id}").text
    assert "Data not stated, scored as confidential" in page
    assert "Access not stated, scored as write" in page


def test_a_ticket_shows_what_would_be_filed(db, agent, reviewer):
    """Covers: M8-REQ-03a"""
    _, ticket = planned(db, agent)
    page = reviewer.get(f"/actions/{ticket.id}").text
    assert ops.view_action(db, agent, ticket.id).payload["summary"] in page
    assert "Filed exactly as shown, once" in page
    assert "Approve and file" in page


def test_a_payload_that_no_longer_fits_says_it_would_fail(db, agent, reviewer):
    """Covers: M8-REQ-03a, ADR-0012"""
    email, _ = planned(db, agent)
    broken = db_actions.propose_action(
        db,
        request_id=email.request_id,
        kind="send_email",
        payload={"to": []},
        proposed_by="agent-1",
    )
    page = reviewer.get(f"/actions/{broken.id}").text
    assert "no longer fits its schema" in page


# Text from outside -----------------------------------------------------------

INJECTED = '<script>alert(1)</script><img src=x onerror="alert(2)">'


def test_an_email_cannot_inject_markup(db, agent, reviewer):
    """Covers: M8-REQ-03b"""
    email, _ = planned(db, agent, subject=f"Hi {INJECTED}", body=f"Body {INJECTED}")
    for path in (f"/actions/{email.id}", "/queue"):
        page = reviewer.get(path).text
        assert "<script>" not in page
        assert "<img" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in reviewer.get(f"/actions/{email.id}").text


def test_a_vendor_name_with_markup_is_escaped_too(db, agent, reviewer):
    """Covers: M8-REQ-03b"""
    facts = VendorFacts(vendor_name="<b>Evil</b> Ltd", data_categories=("internal",))
    email, _ = planned(db, agent, facts=facts)
    for path in (f"/actions/{email.id}", "/queue"):
        page = reviewer.get(path).text
        assert "<b>Evil</b>" not in page
        assert "&lt;b&gt;Evil&lt;/b&gt; Ltd" in page


def test_outside_text_is_set_apart_from_system_text(db, agent, reviewer):
    """Covers: M8-REQ-03b"""
    email, _ = planned(db, agent, subject="Unique subject 7", body="Unique body 7")
    page = reviewer.get(f"/actions/{email.id}").text
    assert re.search(r'class="stain-subject outside">Unique subject 7<', page)
    assert re.search(r'class="stain-body outside">Unique body 7<', page)
    assert re.search(r'class="outside">clinops@pharma\.example<', page)


# Deciding --------------------------------------------------------------------


def decide(client, action, decision="approved", *, version=None, note=None, csrf=None):
    data = {
        "csrf": csrf if csrf is not None else csrf_of(client),
        "version": str(action.version if version is None else version),
        "decision": decision,
    }
    if note is not None:
        data["note"] = note
    return client.post(f"/actions/{action.id}/decision", data=data)


def test_approving_records_the_decision_and_shows_it(db, agent, reviewer):
    """Covers: M8-REQ-03c, JD-S3"""
    email, _ = planned(db, agent)
    response = decide(reviewer, email, note="checked the recipient")
    assert response.status_code == 303
    assert response.headers["location"] == f"/actions/{email.id}"
    decided = db_actions.get_action(db, email.id)
    assert decided.status is ActionStatus.APPROVED
    assert decided.decided_by == "reviewer-1"
    assert decided.decision_note == "checked the recipient"
    page = reviewer.get(f"/actions/{email.id}").text
    assert "Approved by" in page and "checked the recipient" in page
    assert 'value="approved"' not in page  # no second decision offered
    audit = list_audit(db, entity_type="action", entity_id=email.id)
    assert audit[-1].action == "action.approved" and audit[-1].actor == "reviewer-1"


def test_rejecting_records_the_decision(db, agent, reviewer):
    """Covers: M8-REQ-03c"""
    email, _ = planned(db, agent)
    assert decide(reviewer, email, "rejected").status_code == 303
    assert status_of(db, email.id) is ActionStatus.REJECTED
    assert "Rejected by" in reviewer.get(f"/actions/{email.id}").text


def test_a_blank_note_is_stored_as_no_note(db, agent, reviewer):
    """Covers: M8-REQ-03c"""
    email, _ = planned(db, agent)
    decide(reviewer, email, note="   ")
    assert db_actions.get_action(db, email.id).decision_note is None


def test_a_stale_decision_is_refused_and_changes_nothing(app, db, agent, principals, reviewer):
    """Covers: M8-REQ-03c, ADR-0003"""
    email, _ = planned(db, agent)
    other = create_principal(db, name="reviewer-2", role=Role.REVIEWER, actor="admin-1")
    ops.decide(db, other, email.id, expected_version=email.version, decision=ActionStatus.REJECTED)
    response = decide(reviewer, email, "approved", version=email.version)
    assert response.status_code == 409
    assert "Someone changed this proposal after you opened it" in response.text
    assert "was not applied" in response.text
    decided = db_actions.get_action(db, email.id)
    assert (decided.status, decided.decided_by) == (ActionStatus.REJECTED, "reviewer-2")
    assert "Rejected by" in response.text  # shown as it stands now


def test_deciding_twice_from_the_same_page_is_refused_the_second_time(db, agent, reviewer):
    """Covers: M8-REQ-03c"""
    email, _ = planned(db, agent)
    token = csrf_of(reviewer)
    assert decide(reviewer, email, csrf=token).status_code == 303
    assert decide(reviewer, email, "rejected", csrf=token).status_code == 409
    assert status_of(db, email.id) is ActionStatus.APPROVED


def test_a_reviewer_cannot_decide_their_own_proposal(db, agent, principals, reviewer):
    """Covers: M8-REQ-03c, ADR-0001"""
    email, _ = planned(db, agent)
    own = db_actions.propose_action(
        db,
        request_id=email.request_id,
        kind="send_email",
        payload=email.payload,
        proposed_by="reviewer-1",
    )
    page = reviewer.get(f"/actions/{own.id}").text
    assert "someone else has to countersign it" in page
    assert 'value="approved"' not in page
    response = decide(reviewer, own)  # forged anyway
    assert response.status_code == 403
    assert "You proposed this action, so you cannot decide it" in response.text
    assert status_of(db, own.id) is ActionStatus.PENDING


@pytest.mark.parametrize("role", ["auditor", "agent", "admin"])
def test_a_role_that_cannot_decide_sees_no_controls_and_cannot_forge_one(
    app, db, agent, principals, role
):
    """Covers: M8-REQ-03d, ADR-0001"""
    email, _ = planned(db, agent)
    with browser(app, principals[role]) as client:
        page = client.get(f"/actions/{email.id}").text
        assert f'action="/actions/{email.id}/decision"' not in page
        assert "can read this proposal but not decide it" in page
        response = decide(client, email, csrf=CSRF.search(page).group(1))
    assert response.status_code == 403
    assert status_of(db, email.id) is ActionStatus.PENDING


@pytest.mark.parametrize(
    "change",
    [
        {"version": ""},
        {"version": "one"},
        {"version": "-1"},
        {"decision": "executed"},
        {"decision": ""},
        {"note": "x" * (NOTE_MAX + 1)},
    ],
)
def test_an_incomplete_decision_form_changes_nothing(db, agent, reviewer, change):
    """Covers: M8-REQ-03c"""
    email, _ = planned(db, agent)
    data = {"csrf": csrf_of(reviewer), "version": str(email.version), "decision": "approved"}
    data |= change
    response = reviewer.post(f"/actions/{email.id}/decision", data=data)
    assert response.status_code == 400
    assert status_of(db, email.id) is ActionStatus.PENDING


def test_a_decision_without_the_csrf_token_changes_nothing(db, agent, reviewer):
    """Covers: M8-REQ-01d, M8-REQ-03c"""
    email, _ = planned(db, agent)
    response = decide(reviewer, email, csrf="")
    assert response.status_code == 403
    assert status_of(db, email.id) is ActionStatus.PENDING


def test_a_decision_from_another_site_changes_nothing(db, agent, reviewer):
    """Covers: M8-REQ-01d, M8-REQ-03c"""
    email, _ = planned(db, agent)
    response = reviewer.post(
        f"/actions/{email.id}/decision",
        data={"csrf": csrf_of(reviewer), "version": "1", "decision": "approved"},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert status_of(db, email.id) is ActionStatus.PENDING


def test_a_missing_action_is_a_404_with_the_rail(reviewer):
    """Covers: M8-REQ-03a"""
    response = reviewer.get("/actions/999")
    assert response.status_code == 404
    assert 'class="rail"' in response.text
    assert reviewer.get("/actions/not-a-number").status_code == 404


def test_deciding_a_missing_action_is_a_404(reviewer):
    """Covers: M8-REQ-03c"""
    response = reviewer.post(
        "/actions/999/decision",
        data={"csrf": csrf_of(reviewer), "version": "1", "decision": "approved"},
    )
    assert response.status_code == 404


def test_the_screen_offers_the_next_waiting_proposal(db, agent, reviewer):
    """Covers: M8-REQ-02a"""
    email, ticket = planned(db, agent)
    assert f'href="/actions/{ticket.id}">Next waiting' in reviewer.get(f"/actions/{email.id}").text


# Settling an unknown outcome -------------------------------------------------


def settle(client, action, happened, *, version=None):
    return client.post(
        f"/actions/{action.id}/settlement",
        data={
            "csrf": csrf_of(client),
            "version": str(action.version if version is None else version),
            "happened": happened,
        },
    )


def test_an_unknown_outcome_offers_settlement(db, agent, reviewer):
    """Covers: M8-REQ-03e"""
    email, _ = planned(db, agent)
    lost = to_unknown(db, email)
    page = reviewer.get(f"/actions/{lost.id}").text
    assert "Did it happen?" in page
    assert "the mailbox&#39;s sent items" in page


@pytest.mark.parametrize(
    ("happened", "status"), [("yes", ActionStatus.EXECUTED), ("no", ActionStatus.APPROVED)]
)
def test_settling_records_what_the_reviewer_found(db, agent, reviewer, happened, status):
    """Covers: M8-REQ-03e, ADR-0012"""
    email, _ = planned(db, agent)
    lost = to_unknown(db, email)
    response = settle(reviewer, lost, happened)
    assert response.status_code == 303
    assert status_of(db, lost.id) is status
    audit = list_audit(db, entity_type="action", entity_id=lost.id)
    assert audit[-1].action == "action.resolved"
    assert audit[-1].detail["happened"] is (happened == "yes")


def test_a_stale_settlement_is_refused(db, agent, reviewer):
    """Covers: M8-REQ-03e, ADR-0003"""
    email, _ = planned(db, agent)
    lost = to_unknown(db, email)
    assert settle(reviewer, lost, "yes").status_code == 303
    response = settle(reviewer, lost, "no")  # the page it came from is now stale
    assert response.status_code == 409
    assert "your answer was not applied" in response.text
    assert status_of(db, lost.id) is ActionStatus.EXECUTED


def test_an_auditor_cannot_settle(app, db, agent, principals):
    """Covers: M8-REQ-03d, M8-REQ-03e"""
    email, _ = planned(db, agent)
    lost = to_unknown(db, email)
    with browser(app, principals["auditor"]) as client:
        assert "Did it happen?" not in client.get(f"/actions/{lost.id}").text
        assert settle(client, lost, "yes").status_code == 403
    assert status_of(db, lost.id) is ActionStatus.UNKNOWN


@pytest.mark.parametrize("happened", ["", "maybe"])
def test_an_incomplete_settlement_changes_nothing(db, agent, reviewer, happened):
    """Covers: M8-REQ-03e"""
    email, _ = planned(db, agent)
    lost = to_unknown(db, email)
    assert settle(reviewer, lost, happened).status_code == 400
    assert status_of(db, lost.id) is ActionStatus.UNKNOWN


def test_a_new_reviewer_key_sees_the_same_queue(app, db, agent, principals):
    """Covers: M8-REQ-02a"""
    planned(db, agent)
    second = create_principal(db, name="reviewer-2", role=Role.REVIEWER, actor="admin-1")
    with browser(app, issue_key(db, second.id, actor="admin-1")) as client:
        assert "2 proposals waiting" in client.get("/queue").text


def test_the_age_reads_from_the_clock(db, agent, principals):
    """Covers: M8-REQ-02a"""
    planned(db, agent)
    created = datetime.fromisoformat(ops.view_queue(db, agent)[0].created_at)
    later = create_app(
        Settings(db_path=_db_file(db)), clock=lambda: created + timedelta(hours=3, minutes=5)
    )
    with browser(later, principals["reviewer"]) as client:
        assert "3 h 5 min" in client.get("/queue").text


def _db_file(db):
    return db.execute("PRAGMA database_list").fetchone()["file"]


def test_a_decision_at_a_version_the_action_is_not_at_is_refused(db, agent, reviewer):
    """The decision carries the version the reviewer saw, never the current
    one, so a page that showed something else cannot approve this.

    Covers: M8-REQ-03c, ADR-0003"""
    email, _ = planned(db, agent)
    response = decide(reviewer, email, version=email.version + 1)
    assert response.status_code == 409
    assert status_of(db, email.id) is ActionStatus.PENDING
