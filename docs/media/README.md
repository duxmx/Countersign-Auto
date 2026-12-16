# Screenshots and the walkthrough

The images and video here show the dashboard on the synthetic demo data:
the twelve sample emails, all from the reserved `.example` domain. No real
person, company or key appears in them.

They were captured on 15 December 2026 from a scratch database:

```bash
python -m countersign init --with-demo-principals
python -m countersign demo
python -m countersign web
```

Microsoft Edge was driven by Playwright from a script kept outside the
repository, signing in with the demo reviewer's and auditor's keys. Those
keys belonged to the scratch database, which was deleted afterwards. The
stills were taken at 1280 by 960 at twice the pixel density and reduced to
256 colours. The walkthrough was recorded at 1280 by 800.

In the walkthrough the reviewer approves two proposals for request
VR-0001. Then `python -m countersign agent --once` runs from the command
line, off screen, and carries them out through the in-memory mocks. Then
the reviewer opens the request and the audit trail. Nothing was sent or
filed anywhere real.

Taking them was the first time a real browser was driven against the
dashboard, and it found that every form was refused. The fix is described
in `src/countersign/web/security.py`.

| File | Shows |
|---|---|
| `decision.png` | a reviewer's decision screen for a HIGH ticket |
| `unknown-is-risky.png` | a vague request scored CRITICAL because nothing was stated |
| `queue.png` | the approval queue |
| `auditor-read-only.png` | an auditor's view, with no decision controls |
| `requests.png` | requests by status and tier |
| `request.png` | one request after both its proposals were carried out |
| `audit.png` | the audit trail |
| `walkthrough.gif`, `walkthrough.mp4` | sign in, approve two proposals, see them carried out |
