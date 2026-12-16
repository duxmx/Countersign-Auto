"""Regenerate the dashboard screenshots and walkthrough in ``docs/media/``.

Run this after changing the dashboard, so the README shows what the code
does now::

    .venv/Scripts/python -m pip install -r requirements-media.txt
    .venv/Scripts/python scripts/capture_screenshots.py

**Not part of the checks.** It needs Playwright, Pillow and imageio-ffmpeg
(``requirements-media.txt``, kept apart from the runtime and dev
requirements) and an installed Microsoft Edge, or Chrome with
``--browser chrome``. Playwright records video with its own ffmpeg build,
fetched once with ``python -m playwright install ffmpeg``. CI runs only the
helpers that need none of that (``tests/test_capture_screenshots.py``).

What it does, on a scratch database deleted afterwards:

1. ``init --with-demo-principals`` and ``demo``: the twelve synthetic
   sample emails, planned into 24 proposals. The keys printed by ``init``
   are read from its output and never printed.
2. Serves the dashboard on a free local port and drives the browser:
   stills of the queue, a decision screen, a request scored CRITICAL
   because nothing was stated, and an auditor's read-only view; then a
   recorded walkthrough in which the reviewer approves both proposals for
   VR-0001; ``agent --once`` carries them out, off screen, through the
   in-memory mocks; and the reviewer opens the request and the audit trail.
3. Writes the stills reduced to 256 colours, and the walkthrough as MP4 and
   as a GIF small enough for the README.

Every credential variable is cleared from the commands it runs, so the
agent can only reach the mocks, whatever is set in the shell.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from countersign.config import CREDENTIAL_ENV_VARS  # noqa: E402

DEFAULT_OUT = REPO / "docs" / "media"
STILL = {"width": 1280, "height": 960}
VIDEO = {"width": 1280, "height": 800}
_KEY_LINE = re.compile(r"^(?P<name>[\w.-]+) \((?P<role>\w+)\): (?P<key>cs_\S+)$", re.MULTILINE)


def parse_keys(init_output: str) -> dict[str, str]:
    """Each demo principal's key, by name, from what ``init`` printed."""
    keys = {m["name"]: m["key"] for m in _KEY_LINE.finditer(init_output)}
    missing = {"agent", "reviewer", "auditor"} - keys.keys()
    if missing:
        raise SystemExit(f"init printed no key for: {', '.join(sorted(missing))}")
    return keys


def clean_env(base: Mapping[str, str], db: Path) -> dict[str, str]:
    """The environment for every command this script runs: the scratch
    database, ``src`` on the path, and no credential, so the agent can only
    reach the mocks."""
    env = {k: v for k, v in base.items() if k not in CREDENTIAL_ENV_VARS}
    env["COUNTERSIGN_DB"] = str(db)
    env["PYTHONPATH"] = str(SRC)
    return env


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def countersign(env: dict[str, str], *args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "countersign", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        # stderr is JSON logs and error lines; neither carries a key.
        raise SystemExit(f"countersign {args[0]} failed:\n{done.stderr[-2000:]}")
    return done.stdout


def wait_for(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.3)
    raise SystemExit(f"the dashboard did not answer at {url}")


class Session:
    """One browser context signed in as one demo principal."""

    def __init__(self, browser: Any, base: str, keys: dict[str, str], **context: Any) -> None:
        self.base = base
        self.keys = keys
        self.context = browser.new_context(**context)
        self.page = self.context.new_page()

    def sign_in(self, who: str, *, typing: bool = False) -> None:
        page = self.page
        page.goto(f"{self.base}/sign-in")
        if typing:
            page.wait_for_timeout(900)
            page.locator("#key").press_sequentially(self.keys[who], delay=12)
            page.wait_for_timeout(500)
        else:
            page.fill("#key", self.keys[who])
        with page.expect_navigation():
            page.click("button[type=submit]")
        if "/sign-in" in page.url:
            raise SystemExit(f"the dashboard refused the {who}'s key")

    def shot(self, path: str, out: Path) -> None:
        self.page.goto(f"{self.base}{path}")
        self.page.screenshot(path=out)

    def click(self, selector: str) -> None:
        with self.page.expect_navigation():
            self.page.click(selector)

    def scroll_to(self, y: int, steps: int = 25) -> None:
        start = self.page.evaluate("window.scrollY")
        for i in range(1, steps + 1):
            self.page.evaluate(f"window.scrollTo(0, {start + (y - start) * i / steps})")
            self.page.wait_for_timeout(28)


def capture(browser: Any, base: str, keys: dict[str, str], env: dict[str, str], raw: Path) -> Path:
    """Stills to ``raw`` and the walkthrough's video; returns the video."""
    hi = {"viewport": STILL, "device_scale_factor": 2}

    reviewer = Session(browser, base, keys, **hi)
    reviewer.sign_in("reviewer")
    reviewer.shot("/queue", raw / "queue.png")
    reviewer.shot("/actions/2", raw / "decision.png")
    reviewer.shot("/actions/3", raw / "unknown-is-risky.png")
    reviewer.context.close()

    auditor = Session(browser, base, keys, **hi)
    auditor.sign_in("auditor")
    auditor.shot("/actions/4", raw / "auditor-read-only.png")
    auditor.context.close()

    walk = Session(
        browser,
        base,
        keys,
        viewport=VIDEO,
        record_video_dir=str(raw / "video"),
        record_video_size=VIDEO,
    )
    page = walk.page
    walk.sign_in("reviewer", typing=True)
    page.wait_for_timeout(2200)
    page.hover("a[href='/actions/1']")
    page.wait_for_timeout(500)
    walk.click("a[href='/actions/1']")
    page.wait_for_timeout(2500)
    walk.scroll_to(600)
    page.wait_for_timeout(2500)
    walk.scroll_to(1400)
    page.wait_for_timeout(2000)
    page.locator("#note").scroll_into_view_if_needed()
    page.locator("#note").press_sequentially("Scope matches the request", delay=45)
    page.wait_for_timeout(600)
    walk.click("button[value=approved]")
    walk.scroll_to(0)
    page.wait_for_timeout(2200)
    walk.click("text=Next waiting")
    page.wait_for_timeout(2500)
    walk.click("button[value=approved]")
    page.wait_for_timeout(1800)
    countersign({**env, "COUNTERSIGN_AGENT_API_KEY": keys["agent"]}, "agent", "--once")
    walk.click(".rail-links a[href='/requests']")
    page.wait_for_timeout(2000)
    walk.click("a[href='/requests/1']")
    page.wait_for_timeout(2500)
    walk.scroll_to(700)
    page.wait_for_timeout(2500)
    walk.click(".rail-links a[href='/audit']")
    page.wait_for_timeout(3500)
    video = Path(page.video.path())
    walk.context.close()

    after = Session(browser, base, keys, **hi)
    after.sign_in("reviewer")
    after.shot("/requests", raw / "requests.png")
    after.shot("/requests/1", raw / "request.png")
    after.shot("/audit", raw / "audit.png")
    after.context.close()
    return video


def write_media(raw: Path, video: Path, out: Path) -> list[Path]:
    import imageio_ffmpeg
    from PIL import Image

    out.mkdir(parents=True, exist_ok=True)
    written = []
    for still in sorted(raw.glob("*.png")):
        image = Image.open(still).convert("RGB")
        reduced = image.quantize(
            colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
        )
        reduced.save(out / still.name, optimize=True)
        written.append(out / still.name)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    mp4, gif = out / "walkthrough.mp4", out / "walkthrough.gif"
    quiet = [ffmpeg, "-y", "-loglevel", "error"]
    h264 = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "26", "-preset", "slow"]
    subprocess.run(
        [*quiet, "-i", str(video), *h264, "-movflags", "+faststart", str(mp4)], check=True
    )
    palette = (
        "fps=6,scale=800:-1:flags=lanczos,split[a][b];"
        "[a]palettegen=max_colors=64:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=none:diff_mode=rectangle"
    )
    subprocess.run([*quiet, "-i", str(mp4), "-vf", palette, str(gif)], check=True)
    return [*written, mp4, gif]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="default: docs/media")
    parser.add_argument("--browser", choices=("msedge", "chrome"), default="msedge")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        scratch_dir = Path(scratch)
        env = clean_env(os.environ, scratch_dir / "demo.db")
        keys = parse_keys(countersign(env, "init", "--with-demo-principals"))
        countersign({**env, "COUNTERSIGN_AGENT_API_KEY": keys["agent"]}, "demo")
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "countersign", "web", "--port", str(port)],
            cwd=REPO,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for(f"{base}/sign-in")
            raw = scratch_dir / "raw"
            raw.mkdir()
            with sync_playwright() as p:
                browser = p.chromium.launch(channel=args.browser)
                try:
                    video = capture(browser, base, keys, env, raw)
                finally:
                    browser.close()
            written = write_media(raw, video, args.out)
        finally:
            server.terminate()
            server.wait(timeout=10)
        shutil.rmtree(raw, ignore_errors=True)
    for path in written:
        print(f"wrote {path.relative_to(REPO) if path.is_relative_to(REPO) else path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
