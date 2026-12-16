"""The dashboard's skeleton: signing in and out, CSRF, headers, error pages
(M8-REQ-01, M8-REQ-07)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from countersign.auth.principals import deactivate_principal, revoke_key
from countersign.config import Settings
from countersign.db import list_audit
from countersign.web import create_app
from countersign.web.app import COOKIE, STATIC, TEMPLATES, _environment

CSRF = re.compile(r'name="csrf" value="([^"]+)"')


@pytest.fixture
def app(db, tmp_path):
    # ``db`` migrates the file first; the app opens its own connections to it.
    return create_app(Settings(db_path=tmp_path / "countersign.db"))


@pytest.fixture
def client(app):
    with TestClient(app, follow_redirects=False) as client:
        yield client


def sign_in(client, issued):
    response = client.post("/sign-in", data={"key": issued.raw_key})
    assert response.status_code == 303, response.text
    return response


def csrf_of(client, path="/queue"):
    page = client.get(path)
    assert page.status_code == 200, page.text
    return CSRF.search(page.text).group(1)


# Signing in -------------------------------------------------------------------


def test_the_sign_in_page_asks_for_a_key(client):
    """Covers: M8-REQ-01a"""
    page = client.get("/sign-in")
    assert page.status_code == 200
    assert 'type="password"' in page.text
    assert 'name="key"' in page.text


def test_a_good_key_starts_a_session_and_goes_to_the_dashboard(client, principals):
    """Covers: M8-REQ-01a"""
    response = sign_in(client, principals["reviewer"])
    assert response.headers["location"] == "/"
    assert client.get("/").headers["location"] == "/queue"
    page = client.get("/queue")
    assert page.status_code == 200
    assert "reviewer-1" in page.text


def test_the_cookie_is_a_token_not_the_key_and_is_locked_down(client, principals):
    """Covers: M8-REQ-01a, M8-REQ-01d, ADR-0015"""
    reviewer = principals["reviewer"]
    cookie = sign_in(client, reviewer).headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert reviewer.raw_key not in cookie
    flags = [part.strip().lower() for part in cookie.split(";")]
    assert "httponly" in flags
    assert "samesite=strict" in flags
    assert "path=/" in flags
    assert "max-age=28800" in flags


def test_a_bad_key_is_refused_with_one_plain_message(client, db, principals):
    """Covers: M8-REQ-01c"""
    response = client.post("/sign-in", data={"key": principals["reviewer"].raw_key + "x"})
    assert response.status_code == 401
    assert "That key was not accepted" in response.text
    assert "set-cookie" not in response.headers
    assert db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0] == 0


@pytest.mark.parametrize("data", [{}, {"key": ""}, {"key": "not a key"}])
def test_a_missing_or_malformed_key_is_refused_the_same_way(client, data):
    """Covers: M8-REQ-01c"""
    response = client.post("/sign-in", data=data)
    assert response.status_code == 401
    assert "That key was not accepted" in response.text


def test_signing_in_and_out_is_audited(client, db, principals):
    """Covers: M8-REQ-01c"""
    sign_in(client, principals["reviewer"])
    client.post("/sign-out", data={"csrf": csrf_of(client)})
    actions = [e.action for e in list_audit(db) if e.entity_type == "web_session"]
    assert actions == ["session.start", "session.end"]


def test_the_sign_in_page_sends_a_signed_in_person_on(client, principals):
    """Covers: M8-REQ-01a"""
    sign_in(client, principals["reviewer"])
    assert client.get("/sign-in").headers["location"] == "/"


# Every request re-checks the session ---------------------------------------


@pytest.mark.parametrize("path", ["/", "/queue"])
def test_without_a_session_every_page_goes_to_sign_in(client, path):
    """Covers: M8-REQ-01b"""
    response = client.get(path)
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in"


def test_a_forged_cookie_is_no_session(client):
    """Covers: M8-REQ-01b"""
    client.cookies.set(COOKIE, "made-up")
    response = client.get("/queue")
    assert response.headers["location"] == "/sign-in"
    assert f"{COOKIE}=" in response.headers["set-cookie"]  # cleared


def test_revoking_the_key_ends_the_session_on_the_next_page(client, db, principals):
    """Covers: M8-REQ-01b, ADR-0015"""
    reviewer = principals["reviewer"]
    sign_in(client, reviewer)
    assert client.get("/queue").status_code == 200
    revoke_key(db, reviewer.key.id, expected_version=reviewer.key.version, actor="admin-1")
    response = client.get("/queue")
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in"


def test_deactivating_the_principal_ends_the_session_on_the_next_page(client, db, principals):
    """Covers: M8-REQ-01b"""
    reviewer = principals["reviewer"]
    sign_in(client, reviewer)
    deactivate_principal(
        db, reviewer.principal.id, expected_version=reviewer.principal.version, actor="admin-1"
    )
    assert client.get("/queue").headers["location"] == "/sign-in"


def test_signing_out_ends_the_session_even_for_a_copied_cookie(client, principals):
    """Covers: M8-REQ-01b, ADR-0015"""
    sign_in(client, principals["reviewer"])
    copied = client.cookies.get(COOKIE)
    response = client.post("/sign-out", data={"csrf": csrf_of(client)})
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in"
    client.cookies.set(COOKIE, copied)
    assert client.get("/queue").headers["location"] == "/sign-in"


# CSRF and origin -----------------------------------------------------------


@pytest.mark.parametrize("data", [{}, {"csrf": ""}, {"csrf": "wrong"}])
def test_a_post_without_the_sessions_csrf_token_changes_nothing(client, db, principals, data):
    """Covers: M8-REQ-01d"""
    sign_in(client, principals["reviewer"])
    response = client.post("/sign-out", data=data)
    assert response.status_code == 403
    assert "nothing was changed" in response.text
    assert client.get("/queue").status_code == 200  # still signed in
    assert db.execute("SELECT COUNT(*) FROM web_sessions WHERE ended_at IS NULL").fetchone()[0] == 1


def test_another_sessions_csrf_token_is_refused(app, client, principals):
    """Covers: M8-REQ-01d"""
    with TestClient(app, follow_redirects=False) as other:
        sign_in(other, principals["auditor"])
        stolen = csrf_of(other)
    sign_in(client, principals["reviewer"])
    assert client.post("/sign-out", data={"csrf": stolen}).status_code == 403


def test_a_post_from_another_site_is_refused_even_with_the_token(client, principals):
    """Covers: M8-REQ-01d"""
    sign_in(client, principals["reviewer"])
    token = csrf_of(client)
    response = client.post(
        "/sign-out", data={"csrf": token}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert client.get("/queue").status_code == 200


def test_a_sign_in_from_another_site_is_refused(client, db, principals):
    """Covers: M8-REQ-01d"""
    response = client.post(
        "/sign-in",
        data={"key": principals["reviewer"].raw_key},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0] == 0


def test_a_sign_in_with_a_null_origin_is_refused(client, db, principals):
    """Covers: M8-REQ-01d. A sandboxed frame on another site posts with
    ``Origin: null``; it must not pass for the dashboard's own form."""
    response = client.post(
        "/sign-in",
        data={"key": principals["reviewer"].raw_key},
        headers={"Origin": "null"},
    )
    assert response.status_code == 403
    assert db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0] == 0


def test_a_sign_in_from_this_dashboard_is_accepted(client, db, principals):
    """Covers: M8-REQ-01d. What a browser sends once the referrer policy
    lets it: the dashboard's own origin."""
    response = client.post(
        "/sign-in",
        data={"key": principals["reviewer"].raw_key},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert db.execute("SELECT COUNT(*) FROM web_sessions").fetchone()[0] == 1


def test_a_post_from_this_dashboard_passes_the_origin_check(client, principals):
    """Covers: M8-REQ-01d"""
    sign_in(client, principals["reviewer"])
    response = client.post(
        "/sign-out", data={"csrf": csrf_of(client)}, headers={"Origin": "http://testserver"}
    )
    assert response.headers["location"] == "/sign-in"


# The rail shows what the role may use --------------------------------------


def test_the_rail_offers_the_audit_trail_only_to_roles_that_may_read_it(app, principals):
    """Covers: M8-REQ-03d, M8-REQ-05a"""
    seen = {}
    for role in ("reviewer", "auditor", "agent"):
        with TestClient(app, follow_redirects=False) as c:
            sign_in(c, principals[role])
            seen[role] = 'href="/audit"' in c.get("/queue").text
    assert seen == {"reviewer": True, "auditor": True, "agent": False}


def test_the_current_page_is_marked_for_assistive_technology(client, principals):
    """Covers: M8-REQ-02a"""
    sign_in(client, principals["reviewer"])
    assert 'href="/queue" aria-current="page"' in client.get("/queue").text


# Headers and pages ---------------------------------------------------------


def _responses(client, principals):
    yield client.get("/sign-in")
    yield client.post("/sign-in", data={"key": "nope"})
    yield client.get("/static/countersign.css")
    yield client.get("/no-such-page")
    yield sign_in(client, principals["reviewer"])
    yield client.get("/queue")
    yield client.post("/sign-out", data={})


def test_every_response_carries_the_security_headers(client, principals):
    """Covers: M8-REQ-07a"""
    for response in _responses(client, principals):
        headers = response.headers
        policy = headers["content-security-policy"]
        assert "default-src 'none'" in policy
        assert "frame-ancestors 'none'" in policy
        assert "script-src" not in policy
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "same-origin"


def test_the_referrer_policy_lets_a_browser_send_its_own_origin(client):
    """Covers: M8-REQ-01d. Regression: under ``no-referrer`` a browser sends
    ``Origin: null`` on a same-site form post (the Fetch standard's rule for
    serialising a request's origin), so the origin check refused every
    sign-in made in Edge or Chrome. ``same-origin`` keeps the real origin on
    the dashboard's own posts and still sends no referrer to other sites."""
    page = client.get("/sign-in")
    assert page.headers["referrer-policy"] == "same-origin"
    # A meta tag overrides the header, so the page must not undo it.
    assert "no-referrer" not in page.text
    assert '<meta name="referrer" content="same-origin">' in page.text


def test_pages_are_not_cached_but_static_files_may_be(client, principals):
    """Covers: M8-REQ-07a"""
    assert client.get("/sign-in").headers["cache-control"] == "no-store"
    sign_in(client, principals["reviewer"])
    assert client.get("/queue").headers["cache-control"] == "no-store"
    assert "no-store" not in client.get("/static/countersign.css").headers.get("cache-control", "")


def test_an_unexpected_error_is_a_plain_page_with_the_headers(tmp_path):
    """Covers: M8-REQ-07a"""
    unopenable = tmp_path / "a-directory"
    unopenable.mkdir()
    app = create_app(Settings(db_path=unopenable))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/sign-in")
    assert response.status_code == 500
    assert "did not expect" in response.text
    assert "Traceback" not in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]


def test_an_unknown_page_is_a_404_page(client):
    """Covers: M8-REQ-07a"""
    response = client.get("/no-such-page")
    assert response.status_code == 404
    assert "Not found" in response.text


def test_a_wrong_method_is_refused(client):
    """Covers: M8-REQ-07a"""
    assert client.get("/sign-out").status_code == 405


def test_the_fonts_are_served_by_the_app_with_their_licences(client):
    """Covers: M8-REQ-07b"""
    css = client.get("/static/countersign.css").text
    fonts = re.findall(r'url\("([^"]+)"\)', css)
    assert fonts, "the stylesheet declares its fonts"
    for path in fonts:
        response = client.get(f"/static/{path}")
        assert response.status_code == 200, path
        assert response.content[:4] == b"wOF2"
    assert (STATIC / "fonts" / "OFL-SourceSans3.txt").is_file()
    assert (STATIC / "fonts" / "OFL-RobotoMono.txt").is_file()


ANOTHER_HOST = re.compile(r"(?:https?:)?//[a-z0-9.-]+", re.IGNORECASE)


def _shipped_text() -> list[Path]:
    return [*TEMPLATES.rglob("*.html"), *STATIC.rglob("*.css")]


def test_no_template_or_stylesheet_names_another_host(client):
    """Covers: M8-REQ-07b"""
    files = _shipped_text()
    assert files
    for path in files:
        found = ANOTHER_HOST.findall(path.read_text(encoding="utf-8"))
        assert not found, f"{path.name} refers to {found}"


def test_no_rendered_page_names_another_host(client, principals):
    """Covers: M8-REQ-07b"""
    pages = [client.get("/sign-in"), client.get("/no-such-page")]
    sign_in(client, principals["reviewer"])
    pages.append(client.get("/queue"))
    for page in pages:
        assert not ANOTHER_HOST.findall(page.text), page.url


def test_the_dashboard_ships_no_script(client, principals):
    """Covers: M8-REQ-07a"""
    sign_in(client, principals["reviewer"])
    for path in ("/sign-in", "/queue", "/no-such-page"):
        assert "<script" not in client.get(path).text.lower()
    assert not list(STATIC.rglob("*.js"))


def test_every_template_escapes_what_it_is_given():
    """Covers: M8-REQ-03b"""
    env = _environment()
    assert env.from_string("{{ x }}").render(x="<script>x</script>") == (
        "&lt;script&gt;x&lt;/script&gt;"
    )
    page = env.get_template("error.html").render(
        session=None, nav=(), active=None, title="<i>t</i>", message="<b>m</b>", code=404
    )
    assert "<i>t</i>" not in page
    assert "&lt;b&gt;m&lt;/b&gt;" in page


def _tokens() -> dict[str, str]:
    css = (STATIC / "countersign.css").read_text(encoding="utf-8")
    return dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-f]{6});", css))


def _contrast(a: str, b: str) -> float:
    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(
    ("text", "ground", "floor"),
    [
        ("ink", "glass", 4.5),
        ("ink-2", "glass", 4.5),
        ("ink-2", "sheet", 4.5),
        ("eosin", "sheet", 4.5),
        ("eosin-from", "eosin-wash", 4.5),
        ("eosin-ink", "eosin-wash", 4.5),
        ("hema-text", "hema", 4.5),
        ("hema-muted", "hema", 4.5),
        ("hema", "hema-wash", 4.5),
        ("low", "sheet", 4.5),
        ("low", "glass", 4.5),
        ("medium", "sheet", 4.5),
        ("medium", "glass", 4.5),
        ("high", "sheet", 4.5),
        ("high", "glass", 4.5),
        ("critical", "sheet", 4.5),
        ("critical", "glass", 4.5),
        ("refused", "refused-wash", 4.5),
        # A control's edge, not text: 3:1 (WCAG 1.4.11).
        ("control-edge", "sheet", 3.0),
    ],
)
def test_the_palette_meets_wcag_aa(text, ground, floor):
    """Covers: M8-REQ-03b"""
    tokens = _tokens()
    assert _contrast(tokens[text], tokens[ground]) >= floor


# The size of a form ------------------------------------------------------------


def test_a_form_too_large_to_be_ours_is_refused_before_it_is_read(client):
    """The sign-in form can be posted by anyone who can reach the port, so
    its body is bounded before it is parsed.

    Covers: M8-REQ-07, JD-R5
    """
    from countersign.web.security import MAX_FORM_BYTES

    response = client.post("/sign-in", data={"key": "k" * (MAX_FORM_BYTES + 1)})
    assert response.status_code == 413
    assert "default-src 'none'" in response.headers["content-security-policy"]
    # An ordinary form still gets its ordinary answer.
    assert client.post("/sign-in", data={"key": "not-a-key"}).status_code == 401


def test_a_form_that_hides_its_size_is_refused_once_it_passes_the_limit(client):
    """Covers: M8-REQ-07, JD-R5"""
    from countersign.web.security import MAX_FORM_BYTES

    def chunks():
        yield b"key="
        for _ in range(MAX_FORM_BYTES // 1024 + 2):
            yield b"k" * 1024

    response = client.post(
        "/sign-in",
        content=chunks(),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert "Form too large" in response.text


def test_the_api_keeps_its_own_larger_limit(client):
    """The dashboard's form limit does not shrink what the API accepts:
    a body between the two reaches the API's key check.

    Covers: M9-REQ-06d
    """
    from countersign.web.security import MAX_FORM_BYTES

    body = {"untrusted_body": "x" * (MAX_FORM_BYTES * 2)}
    assert client.post("/api/v1/requests", json=body).status_code == 401
