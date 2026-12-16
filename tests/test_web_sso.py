"""Signing people in to the dashboard with Microsoft, end to end against a
fake Microsoft (M13, ADR-0020).

The test client applies cookie paths but not SameSite rules, so what the
Lax attempt cookie and the continue page are for is shown by the live
check, not here (``docs/sso-live-run.md``).
"""

from __future__ import annotations

import logging
import re

import pytest
from fakes.oidc import ALICE, BOB, CLIENT_ID, CLIENT_SECRET, TENANT_ID, FakeMicrosoft, config
from fakes.web import planned
from fakes.wiring import http_service
from starlette.testclient import TestClient

from countersign import operations as ops
from countersign.auth.identities import issue_enrolment_code, link_identity, unlink_identity
from countersign.auth.oidc import Provider
from countersign.auth.principals import deactivate_principal
from countersign.config import Settings
from countersign.db import list_audit
from countersign.web import create_app
from countersign.web.app import ATTEMPT_COOKIE, COOKIE, SIGN_IN_PROBLEMS, WRONG_CODE

ORIGIN = "http://localhost:8000"
CSRF = re.compile(r'name="csrf" value="([^"]+)"')


@pytest.fixture
def microsoft():
    return FakeMicrosoft()


@pytest.fixture
def settings(db, tmp_path):
    return Settings(
        db_path=tmp_path / "countersign.db",
        oidc_tenant_id=TENANT_ID,
        oidc_client_id=CLIENT_ID,
        oidc_client_secret=CLIENT_SECRET,
    )


@pytest.fixture
def app(settings, microsoft):
    provider = Provider(config(), http_service("microsoft sign-in", microsoft))
    return create_app(settings, provider=provider, origin=ORIGIN)


@pytest.fixture
def client(app):
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        yield client


@pytest.fixture
def reviewer(principals):
    return principals["reviewer"].principal


def _link(db, principal, object_id=ALICE):
    return link_identity(
        db,
        principal.id,
        tenant_id=TENANT_ID,
        object_id=object_id,
        username="alice@example.test",
        actor="admin-1",
    )


def to_microsoft(client) -> str:
    response = client.get("/sign-in/microsoft")
    assert response.status_code == 303, response.text
    return response.headers["location"]


def back_from_microsoft(client, microsoft, **claims):
    code, state = microsoft.sign_in(to_microsoft(client), **claims)
    return client.get("/sign-in/callback", params={"code": code, "state": state})


def sessions_in(db) -> int:
    return db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0]


def _problem(response, key):
    assert SIGN_IN_PROBLEMS[key] in response.text, response.text


# The sign-in page -----------------------------------------------------------------


def test_the_sign_in_page_offers_only_microsoft(client):
    """Covers: M13-REQ-02a, M13-REQ-02e"""
    page = client.get("/sign-in")
    assert page.status_code == 200
    assert 'href="/sign-in/microsoft"' in page.text
    assert 'name="key"' not in page.text
    assert "Demo mode" not in page.text


@pytest.mark.parametrize("role", ["admin", "agent", "reviewer", "auditor"])
def test_no_key_opens_the_dashboard_under_single_sign_on(client, db, principals, role):
    """Covers: M13-REQ-02e"""
    response = client.post("/sign-in", data={"key": principals[role].raw_key})
    assert response.status_code == 403
    _problem(response, "keys")
    assert COOKIE not in response.headers.get("set-cookie", "")
    assert sessions_in(db) == 0


def test_without_single_sign_on_the_key_page_says_it_is_the_demo_mode(db, tmp_path):
    """Covers: M13-REQ-01b, ADR-0006"""
    app = create_app(Settings(db_path=tmp_path / "countersign.db"))
    with TestClient(app, follow_redirects=False) as client:
        page = client.get("/sign-in")
        assert 'name="key"' in page.text
        assert "Demo mode" in page.text
        assert "COUNTERSIGN_OIDC_CLIENT_SECRET" in page.text
        for path in ("/sign-in/microsoft", "/sign-in/callback"):
            assert client.get(path).status_code == 404
        assert client.post("/sign-in/enrol", data={"code": "x"}).status_code == 404


# Going to Microsoft ---------------------------------------------------------------


def test_going_to_microsoft_sets_a_short_lax_attempt_cookie(client, db):
    """Covers: M13-REQ-02a, M13-REQ-02b"""
    response = client.get("/sign-in/microsoft")
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(f"https://login.microsoftonline.com/{TENANT_ID}/oauth2/v2.0/")
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fsign-in%2Fcallback" in location
    flags = [p.strip().lower() for p in response.headers["set-cookie"].split(";")]
    assert flags[0].startswith(f"{ATTEMPT_COOKIE}=")
    assert {"httponly", "samesite=lax", "path=/sign-in", "max-age=600"} <= set(flags)
    (state,) = [r[0] for r in db.execute("SELECT state FROM sign_in_attempts")]
    assert f"state={state}" in location


def test_starting_from_another_host_moves_to_the_registered_one_first(app, db):
    """The attempt cookie has to be on the host Microsoft sends the browser
    back to.

    Covers: M13-REQ-02b
    """
    with TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False) as other:
        response = other.get("/sign-in/microsoft")
    assert response.status_code == 303
    assert response.headers["location"] == f"{ORIGIN}/sign-in/microsoft"
    assert db.execute("SELECT COUNT(*) FROM sign_in_attempts").fetchone()[0] == 0


def test_microsoft_unreachable_is_said_plainly(client, microsoft):
    """Covers: M13-REQ-02d"""
    import httpx2

    microsoft.failures.add(httpx2.ConnectError, times=10)
    response = client.get("/sign-in/microsoft")
    assert response.status_code == 502
    _problem(response, "unavailable")


# Coming back ----------------------------------------------------------------------


def test_a_linked_account_gets_a_session_through_a_continue_page(client, db, microsoft, reviewer):
    """Covers: M13-REQ-04b, M13-REQ-06a, M13-REQ-06b, M13-REQ-06c"""
    linked = _link(db, reviewer)
    response = back_from_microsoft(client, microsoft)
    assert response.status_code == 200
    assert '<meta http-equiv="refresh" content="0; url=/">' in response.text
    assert 'href="/"' in response.text
    cookies = response.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(f"{COOKIE}="))
    flags = [p.strip().lower() for p in session.split(";")]
    assert {"httponly", "samesite=strict", "path=/", "max-age=28800"} <= set(flags)
    assert any(c.startswith(f'{ATTEMPT_COOKIE}=""') for c in cookies)
    assert client.get("/").headers["location"] == "/queue"
    page = client.get("/queue")
    assert page.status_code == 200 and reviewer.name in page.text
    start = [e for e in list_audit(db) if e.action == "session.start"][-1]
    assert (start.actor, start.detail) == (
        reviewer.name,
        {"method": "microsoft", "identity_id": linked.id},
    )


def test_an_unlinked_account_is_asked_for_a_code_and_gets_nothing_else(client, db, microsoft):
    """Covers: M13-REQ-04b"""
    response = back_from_microsoft(client, microsoft)
    assert response.status_code == 200
    assert "alice@example.test" in response.text
    assert 'action="/sign-in/enrol"' in response.text
    assert COOKIE not in response.headers.get("set-cookie", "")
    assert sessions_in(db) == 0
    assert client.get("/queue").headers["location"] == "/sign-in"


def test_the_right_code_links_the_account_and_signs_in(client, db, microsoft, reviewer):
    """Covers: M13-REQ-05b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    back_from_microsoft(client, microsoft)
    response = client.post("/sign-in/enrol", data={"code": code}, headers={"Origin": ORIGIN})
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert client.get("/queue").status_code == 200
    (link,) = ops.view_links(db, _admin(db)).values()
    assert (link.principal_id, link.object_id) == (reviewer.id, ALICE)


def test_next_time_the_account_goes_straight_in(app, db, microsoft, reviewer):
    """Covers: M13-REQ-05b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as first:
        back_from_microsoft(first, microsoft)
        first.post("/sign-in/enrol", data={"code": code})
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as later:
        assert back_from_microsoft(later, microsoft).status_code == 200
        assert later.get("/queue").status_code == 200


def test_the_fifth_wrong_code_ends_the_attempt(client, db, microsoft, reviewer):
    """Covers: M13-REQ-05c"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    back_from_microsoft(client, microsoft)
    for _ in range(4):
        response = client.post("/sign-in/enrol", data={"code": "0" * 20})
        assert response.status_code == 401
        assert WRONG_CODE in response.text
    response = client.post("/sign-in/enrol", data={"code": "0" * 20})
    assert response.status_code == 401
    _problem(response, "too many")
    # Even the right code is too late for this attempt.
    response = client.post("/sign-in/enrol", data={"code": code})
    assert response.status_code == 400
    assert sessions_in(db) == 0


def test_an_enrolment_from_another_site_is_refused(client, db, microsoft, reviewer):
    """Covers: M13-REQ-06b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    back_from_microsoft(client, microsoft)
    response = client.post(
        "/sign-in/enrol", data={"code": code}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    assert sessions_in(db) == 0


def test_a_code_without_a_microsoft_sign_in_does_nothing(client, db, reviewer):
    """Covers: M13-REQ-04b"""
    code = issue_enrolment_code(db, reviewer.id, actor="admin-1").code
    to_microsoft(client)  # an attempt, but Microsoft never vouched for anyone
    response = client.post("/sign-in/enrol", data={"code": code})
    assert response.status_code == 400
    _problem(response, "expired")
    assert sessions_in(db) == 0


# Callbacks that start nothing -----------------------------------------------------


def test_a_replayed_callback_starts_nothing(client, db, microsoft, reviewer):
    """Covers: M13-REQ-02c"""
    _link(db, reviewer)
    code, state = microsoft.sign_in(to_microsoft(client))
    assert client.get("/sign-in/callback", params={"code": code, "state": state}).status_code == 200
    client.cookies.clear()
    client.cookies.set(ATTEMPT_COOKIE, "anything", path="/sign-in")
    response = client.get("/sign-in/callback", params={"code": code, "state": state})
    assert response.status_code == 400
    assert sessions_in(db) == 1


def test_a_callback_this_browser_did_not_start_is_refused(app, db, microsoft, reviewer):
    """Someone else's code, sent to a victim's browser, must not sign the
    victim in as someone else.

    Covers: M13-REQ-02c
    """
    _link(db, reviewer)
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as attacker:
        code, state = microsoft.sign_in(to_microsoft(attacker))
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as victim:
        response = victim.get("/sign-in/callback", params={"code": code, "state": state})
    assert response.status_code == 400
    _problem(response, "expired")
    assert sessions_in(db) == 0


def test_a_wrong_state_spends_the_attempt(client, db, microsoft, reviewer):
    """Covers: M13-REQ-02c"""
    _link(db, reviewer)
    code, state = microsoft.sign_in(to_microsoft(client))
    assert client.get(
        "/sign-in/callback", params={"code": code, "state": "x" * 43}
    ).status_code == (400)
    response = client.get("/sign-in/callback", params={"code": code, "state": state})
    assert response.status_code == 400
    assert sessions_in(db) == 0


def test_an_expired_attempt_starts_nothing(client, db, microsoft, reviewer):
    """Covers: M13-REQ-02b"""
    _link(db, reviewer)
    code, state = microsoft.sign_in(to_microsoft(client))
    db.execute("UPDATE sign_in_attempts SET created_at = '2000-01-01', expires_at = '2000-01-02'")
    response = client.get("/sign-in/callback", params={"code": code, "state": state})
    assert response.status_code == 400
    assert sessions_in(db) == 0


def test_microsoft_saying_no_is_shown_without_its_words(client, db, microsoft):
    """Covers: M13-REQ-02d"""
    _, state = microsoft.sign_in(to_microsoft(client))
    response = client.get(
        "/sign-in/callback",
        params={
            "error": "access_denied",
            "error_description": "<b>Call 555-0100 to restore access</b>",
            "state": state,
        },
    )
    assert response.status_code == 401
    _problem(response, "cancelled")
    assert "555-0100" not in response.text
    assert sessions_in(db) == 0


def test_a_token_that_fails_a_check_starts_nothing_and_logs_which(
    client, db, microsoft, reviewer, caplog
):
    """Covers: M13-REQ-03d"""
    _link(db, reviewer)
    caplog.set_level(logging.INFO, logger="countersign")
    response = back_from_microsoft(client, microsoft, aud="someone-elses-app")
    assert response.status_code == 401
    _problem(response, "unverified")
    assert "audience" not in response.text
    assert sessions_in(db) == 0
    (record,) = [r for r in caplog.records if r.getMessage() == "sign-in refused"]
    assert record.check == "audience"
    assert "eyJ" not in caplog.text  # no token, or any part of one, is logged


def test_a_deactivated_principal_is_not_let_in(client, db, microsoft, reviewer):
    """Covers: M13-REQ-04b, M13-REQ-06a"""
    _link(db, reviewer)
    deactivate_principal(db, reviewer.id, expected_version=reviewer.version, actor="admin-1")
    response = back_from_microsoft(client, microsoft)
    assert response.status_code == 403
    _problem(response, "no access")
    assert sessions_in(db) == 0


def test_another_account_in_the_tenant_gets_nothing(client, db, microsoft, reviewer):
    """Being in the tenant is not being allowed in.

    Covers: M13-REQ-04b
    """
    _link(db, reviewer)
    response = back_from_microsoft(client, microsoft, object_id=BOB)
    assert 'action="/sign-in/enrol"' in response.text
    assert sessions_in(db) == 0


# After signing in -----------------------------------------------------------------


def test_unlinking_ends_the_session_on_the_next_click(client, db, microsoft, reviewer):
    """Covers: M13-REQ-05d, M13-REQ-06a"""
    linked = _link(db, reviewer)
    back_from_microsoft(client, microsoft)
    assert client.get("/queue").status_code == 200
    unlink_identity(db, linked.id, expected_version=linked.version, actor="admin-1")
    assert client.get("/queue").headers["location"] == "/sign-in"


def test_forms_still_need_the_sessions_csrf_token(client, db, microsoft, principals, reviewer):
    """Covers: M13-REQ-06b"""
    _link(db, reviewer)
    back_from_microsoft(client, microsoft)
    agent = principals["agent"].principal
    action_id = planned(db, agent)[0].id
    url = f"/actions/{action_id}/decision"
    form = {"decision": "rejected", "version": "1", "note": "No."}
    assert client.post(url, data=form).status_code == 403
    token = CSRF.search(client.get(f"/actions/{action_id}").text).group(1)
    assert client.post(url, data={**form, "csrf": token}).status_code == 303


def test_software_keeps_its_keys_under_single_sign_on(client, principals):
    """Covers: M13-REQ-07a"""
    key = principals["agent"].raw_key
    response = client.get("/api/v1/monitor", headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 200


def _admin(db):
    from countersign.auth.principals import get_principal_by_name

    return get_principal_by_name(db, "admin-1")


def test_no_secret_code_or_token_reaches_the_log(app, db, microsoft, reviewer):
    """Sign-ins that work and sign-ins that are refused, logged at DEBUG
    with no secrets handed to the redactor: nothing secret is logged in
    the first place.

    Covers: M13-REQ-01e, M13-REQ-03d
    """
    import io

    from countersign.logs import ROOT_LOGGER, configure_logging

    _link(db, reviewer)
    logger = logging.getLogger(ROOT_LOGGER)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)
    secrets_seen = [CLIENT_SECRET]
    try:
        with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
            url = to_microsoft(client)
            code, state = microsoft.sign_in(url)
            secrets_seen += [code, state]
            client.get("/sign-in/callback", params={"code": code, "state": state})
            secrets_seen.append(client.cookies.get(COOKIE))
        with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
            code, state = microsoft.sign_in(to_microsoft(client), aud="someone-elses-app")
            secrets_seen += [code, state]
            client.get("/sign-in/callback", params={"code": code, "state": state})
        verifiers = [r[0] for r in db.execute("SELECT code_verifier FROM sign_in_attempts")]
        nonces = [r[0] for r in db.execute("SELECT nonce FROM sign_in_attempts")]
    finally:
        logger.handlers[:], logger.level, logger.propagate = saved
    text = stream.getvalue()
    assert "sign-in refused" in text and "external call" in text
    for secret in [*secrets_seen, *verifiers, *nonces]:
        assert secret and secret not in text
    assert "eyJ" not in text
