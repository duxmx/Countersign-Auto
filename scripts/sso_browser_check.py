"""Sign in to the dashboard with Microsoft in a real browser, against the
fake Microsoft from the tests (M13).

The test client applies cookie paths but not SameSite rules. This script
shows what the test suite cannot: that the Lax attempt cookie comes back
when the browser returns from Microsoft's site, and that the Strict session
cookie works after the continue page. Requests to login.microsoftonline.com
are answered inside the browser by the fake, which serves a page there with
a link back, so the browser does leave the dashboard's site and return from
another one. Nothing is sent to Microsoft.

It needs the media requirements (Playwright) and Microsoft Edge or Chrome:

    pip install -r requirements-media.txt
    python scripts/sso_browser_check.py [--browser chrome] [--shots DIR]

Exit 0 when every step holds, 1 otherwise.
"""

from __future__ import annotations

import argparse
import io
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "tests")]

import uvicorn  # noqa: E402
from fakes.oidc import CLIENT_ID, CLIENT_SECRET, TENANT_ID, FakeMicrosoft, config  # noqa: E402
from fakes.wiring import http_service  # noqa: E402
from playwright.sync_api import Page, Route, sync_playwright  # noqa: E402
from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402

from countersign.auth import Role  # noqa: E402
from countersign.auth.identities import issue_enrolment_code  # noqa: E402
from countersign.auth.oidc import Provider  # noqa: E402
from countersign.auth.principals import bootstrap_admin, create_principal  # noqa: E402
from countersign.config import Settings  # noqa: E402
from countersign.db import connect  # noqa: E402
from countersign.web import create_app  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--browser", choices=["msedge", "chrome"], default="msedge")
    parser.add_argument("--shots", type=Path, help="save a screenshot of each step here")
    args = parser.parse_args(argv)

    work = Path(tempfile.mkdtemp(prefix="countersign-sso-"))
    conn = connect(work / "sso.db")
    bootstrap_admin(conn, name="admin")
    reviewer = create_principal(conn, name="reviewer", role=Role.REVIEWER, actor="admin")
    code = issue_enrolment_code(conn, reviewer.id, actor="admin").code
    conn.close()

    port = free_port()
    origin = f"http://localhost:{port}"
    microsoft = FakeMicrosoft()
    settings = Settings(
        db_path=work / "sso.db",
        oidc_tenant_id=TENANT_ID,
        oidc_client_id=CLIENT_ID,
        oidc_client_secret=CLIENT_SECRET,
    )
    provider = Provider(config(), http_service("microsoft sign-in", microsoft))
    app = create_app(settings, provider=provider, origin=origin)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    def microsoft_page(route: Route) -> None:
        code_, state = microsoft.sign_in(route.request.url)
        back = f"{origin}/sign-in/callback?code={code_}&state={state}"
        route.fulfill(
            status=200,
            content_type="text/html",
            body=f'<!doctype html><a id="back" href="{back}">Back to Countersign</a>',
        )

    def trip_to_microsoft(page: Page) -> None:
        # What the dashboard's link does: a 303 to Microsoft. Taken in two
        # steps because Playwright cannot intercept a navigation that
        # arrives by redirect.
        started = page.request.get(f"{origin}/sign-in/microsoft", max_redirects=0)
        assert started.status == 303, started.status
        page.goto(started.headers["location"])
        assert page.url.startswith("https://login.microsoftonline.com/"), page.url
        page.click("#back")
        page.wait_for_load_state()

    def shot(page: Page, name: str) -> None:
        # The same size and palette as the stills in docs/media, so these
        # can sit beside them.
        if args.shots:
            from PIL import Image

            args.shots.mkdir(parents=True, exist_ok=True)
            image = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
            reduced = image.quantize(
                colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
            )
            reduced.save(args.shots / f"{name}.png", optimize=True)

    checks: list[tuple[str, bool]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.browser)
        context = browser.new_context(
            viewport={"width": 1280, "height": 960}, device_scale_factor=2
        )
        page = context.new_page()
        page.route("https://login.microsoftonline.com/**", microsoft_page)

        page.goto(f"http://127.0.0.1:{port}/sign-in")
        shot(page, "sign-in-microsoft")
        trip_to_microsoft(page)
        shot(page, "enrol")
        checks.append(
            (
                "the attempt cookie came back from Microsoft's site",
                page.locator("#code").count() == 1,
            )
        )
        page.fill("#code", "0" * 20)
        page.click("text=Link my account")
        checks.append(("a wrong code is refused", "did not work" in page.content()))
        page.fill("#code", code.lower())
        page.click("text=Link my account")
        page.wait_for_load_state()
        shot(page, "enrolled")
        checks.append(("the right code links and signs in", page.url == f"{origin}/queue"))

        page.click("text=Sign out")
        page.wait_for_load_state()
        trip_to_microsoft(page)
        try:
            page.wait_for_url(f"{origin}/queue", timeout=5000)
            arrived = True
        except PlaywrightTimeout:
            arrived = False
        shot(page, "second-sign-in")
        checks.append(("the continue page carries the Strict session cookie", arrived))
        cookies = {c["name"]: c for c in page.context.cookies()}
        session = cookies.get("cs_session", {})
        checks.append(
            (
                "the session cookie is Strict and HttpOnly, the attempt cookie gone",
                session.get("sameSite") == "Strict"
                and session.get("httpOnly") is True
                and "cs_sign_in" not in cookies,
            )
        )
        browser.close()
    server.should_exit = True
    shutil.rmtree(work, ignore_errors=True)

    for label, held in checks:
        print(f"{'ok  ' if held else 'FAIL'} {label}")
    return 0 if all(held for _, held in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
