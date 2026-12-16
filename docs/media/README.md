# Screenshots and the walkthrough

The images and video here show the dashboard on the synthetic demo data:
the twelve sample emails, all from the reserved `.example` domain. No real
person, company or key appears in them.

## Regenerating them

After a change to the dashboard, run:

```bash
.venv/Scripts/python -m pip install -r requirements-media.txt
.venv/Scripts/python -m playwright install ffmpeg   # once, for recording video
.venv/Scripts/python scripts/capture_screenshots.py
```

`scripts/capture_screenshots.py` builds a scratch database with
`init --with-demo-principals` and `demo`, serves the dashboard on a free
local port with single sign-on against the fake Microsoft from the tests,
and drives Microsoft Edge with Playwright (`--browser chrome` for Chrome).
The browser's requests to `login.microsoftonline.com` are intercepted by
Playwright and answered by the fake, which signs real RS256 tokens, so
nothing reaches Microsoft and the account shown, `alice@example.test`, is
made up. It clears every credential variable first, so the agent it runs
can only reach the in-memory mocks, and it deletes the database and its
keys afterwards. The capture is not part of the checks; CI tests only its
helpers (`tests/test_capture_screenshots.py`).

The SSO stills (`sign-in-microsoft.png`, `enrol.png`) are captured before
the reviewer's identity is linked, so the sign-in page and the first
sign-in enrolment form appear as they would to a new person. The other
stills and the walkthrough are captured after linking, so the reviewer
signs in through Microsoft and lands on the queue.

Stills are taken at 1280 by 960 at twice the pixel density and reduced to
256 colours. The walkthrough is recorded at 1280 by 800. The GIF runs at 6
frames a second, 800 pixels wide, so it stays near 2 MB.

## What the walkthrough shows

The reviewer signs in with Microsoft, approves the two proposals for
request VR-0001. Then `python -m countersign agent --once` runs off screen
and carries them out through the mocks. Then the reviewer opens the
request and the audit trail. Nothing is sent or filed anywhere real.

Taking the first set of these was the first time I drove a real browser
against the dashboard, and it found that every form was refused. The fix is
described in `src/countersign/web/security.py`.

| File | Shows |
|---|---|
| `decision.png` | a reviewer's decision screen for a HIGH ticket |
| `unknown-is-risky.png` | a vague request scored CRITICAL because nothing was stated |
| `queue.png` | the approval queue |
| `auditor-read-only.png` | an auditor's view, with no decision controls |
| `requests.png` | open requests counted by tier, and the list by status |
| `request.png` | one request after both its proposals were carried out |
| `audit.png` | the audit trail |
| `walkthrough.gif`, `walkthrough.mp4` | sign in with Microsoft, approve two proposals, see them carried out |
| `sign-in-microsoft.png` | the sign-in page when people sign in with Microsoft |
| `enrol.png` | a first sign-in, asking for an enrolment code |
