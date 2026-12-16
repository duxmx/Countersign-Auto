# Countersign

**Governed automation for vendor risk onboarding.**

Before a company shares data with a new vendor, someone has to check that the
vendor is safe: what data it will touch, whether it connects to internal
systems, how risky it is. Today that is a manual chain across email and
ticketing systems: read the request, judge the risk, send a questionnaire,
open a ticket, chase status. It is slow, inconsistent, and leaves a thin
record of who decided what.

Countersign automates the paperwork and keeps the decision with a person. An
agent reads incoming requests, extracts the facts, applies an explicit risk
policy, and drafts the questionnaire and ticket. **Nothing reaches another
system until a human countersigns it**, and every step is written to an
append-only audit log.

## What it looks like

![A reviewer's decision screen: the email as received on the left, the facts read from it and why it scored HIGH, and on the right the exact ticket that would be filed, with Reject and Approve](docs/media/decision.png)

A reviewer's decision screen. On the left are the email as it arrived, the
facts read from it and every risk signal with its points. On the right is
the exact ticket that would be filed. Nothing is filed until the reviewer
approves.

![A reviewer signs in, opens the first proposal, approves the questionnaire email with a note, approves the review ticket, then opens the request and the audit trail](docs/media/walkthrough.gif)

A reviewer signs in, approves a questionnaire email and a review ticket,
then sees them carried out on the request page and in the audit trail.
The agent ran once from the command line, off screen, between the
approvals and the request page. 36 seconds;
[MP4 version](docs/media/walkthrough.mp4).

| | |
|---|---|
| ![The approval queue](docs/media/queue.png) | ![A CRITICAL request where nothing was stated](docs/media/unknown-is-risky.png) |
| **The queue:** every proposal waiting for a person, oldest first. | **Unknown is risky:** a vague email states nothing, so every field is scored as risky and the request is CRITICAL. |
| ![An auditor's view of a proposal, with no decision controls](docs/media/auditor-read-only.png) | ![The audit trail](docs/media/audit.png) |
| **An auditor** sees everything but cannot decide. | **The audit trail:** every change, which the database refuses to edit or delete. |

All of it is the synthetic demo data (`python -m countersign demo`),
captured from the dashboard in Edge. `docs/media/README.md` says how.

## Status

Every planned milestone, M0 to M12, is done. Each was planned in `specs/`
and pushed before it was built, then closed with a results file.

| Milestone | Status |
|---|---|
| M0 Foundation: skeleton, configuration, CI, decision records | done |
| M1 Data layer: schema, idempotent ingestion, version-checked writes, append-only audit log | done |
| M2 Auth and permissions: hashed API keys, roles, guarded operations | done |
| M3 Extraction: one validated schema, rule-based and Claude extractors, vendor-name grounding | done |
| M4 Risk policy and questionnaires: explainable, versioned tiers; questionnaires scaled to tier | done |
| M5 Email and ticketing connectors: Microsoft Graph and ServiceNow behind mocks, safe retries, JSON logging | done |
| M6 Agent orchestration and approval gate: poll, plan, execute only what was approved, track tickets to closure | done |
| M7 MCP server: the agent's tools for a language model, none of which can approve | done |
| M8 Dashboard: approval queue, decision screen, request monitoring, audit trail | done |
| M9 REST API: intake, reads, monitoring and audit export for other systems, none of it able to approve | done |
| M10 Key management: add principals, issue, rotate and revoke keys, with no way to lock yourself out | done |
| M11 Close by hand: a reviewer closes a stuck request with a reason, once nothing on it is in flight | done |
| M12 Evaluation set: 42 held-out labelled requests, and the rules extractor measured on them | done |

## Documentation

| Read | For |
|---|---|
| `docs/architecture.md` | how the parts fit, the life of a request, where each rule is enforced, what is real or mocked |
| `docs/deployment.md` | installing, configuring, running, backing up and upgrading, and the limits |
| `docs/user-guide.md` | reviewers and auditors using the dashboard |
| `docs/risk-policy.md` | the risk policy, point by point |
| `docs/connectors.md`, `docs/api.md`, `docs/mcp.md` | the mail and ticketing connectors, the REST API, the MCP server |
| `docs/evaluation.md` | how well extraction does on 42 requests it was not built for |
| `docs/mcp-live-run.md`, `docs/servicenow-live-run.md`, `docs/graph-live-run.md` | the runs against live systems, done by hand |
| `docs/adr/` | each design decision and what enforces it |
| `docs/traceability.md` | each line of the target role, and the evidence for it |

## Design principles

These are recorded as decision records in `docs/adr/`, written before the
code that implements them:

- No one, including the agent, can approve their own proposal.
- Risk tiers come from explicit rules that explain themselves, not from a
  language model. The policy is written out in `docs/risk-policy.md`.
- Missing information counts as risk, not as safety.
- The database itself rejects any edit or deletion of an audit log entry.
- Everything runs and is tested with no credentials at all.
- A language model given Countersign's tools can propose but never
  approve, however a vendor email tries to persuade it.
- An action that reaches another system is never repeated blindly: if a
  failure leaves it unclear whether a mail went or a ticket opened, the
  system checks, or reports the outcome as unknown, rather than risk doing
  it twice.

## Running the checks

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Windows
# source .venv/bin/activate && pip install -r requirements-dev.txt  # macOS/Linux
pytest
ruff check .
ruff format --check .
```

CI runs the same checks on every push.

### Extraction with Claude (optional)

With no configuration, extraction uses deterministic rules. **The rules
are narrow.** On 42 held-out requests they found 5 of 36 vendor names and
got data categories right on 7. Most misses read as unknown, which the
policy scores as risk, but 3 of the 42 came out a tier lower than their
labels warrant. The rules were then widened where a miss lowers the score,
and measured on a third batch of 20 new requests: data categories right on
10 (7 before), and answers the policy scores below their labels down from
13 to 7 (`docs/evaluation.md`). Setting
`ANTHROPIC_API_KEY` switches it to Claude (`claude-opus-5-5` by default,
`COUNTERSIGN_LLM_MODEL` to change it), with the rules as the fallback if the
API fails or the answer is unusable. Only that variable is read: a CLI login
on disk does not switch it on.

**The Claude path has not been run against the live API in this project's
checks.** Its tests use a stubbed client shaped like the SDK's response, so
they prove the wiring, the validation and the fallback. Its prompt and
model have been measured on the same 42 held-out requests, run once
through the Claude Code CLI instead of the API: vendor names 93%, data
categories 69%, access 95%, with 2 requests a tier lower than their labels
warrant, both where it guessed "no access" instead of unknown. The prompt
was changed for that and measured on a second batch of 20 new requests:
access right on all 20, and none rated below its labels. On a third batch
of 20 it got access and hosting right on all 20 and rated one request
below its labels, where it read manufacturing recipes as internal rather
than confidential (`docs/evaluation.md`).

### Mail and ticketing (optional)

With no configuration, mail and tickets use in-memory mocks. Setting the
`GRAPH_*` variables switches mail to Microsoft Graph, and the
`SERVICENOW_*` variables switch tickets to ServiceNow. `docs/connectors.md`
lists the variables, the permissions each service needs, and how failures
are handled.

The live connectors are tested against in-memory emulators written from the
public API documentation, which check every request's shape and drive every
failure path, but cannot catch a misreading the emulator shares.
**ServiceNow has been run by hand against a developer instance**, three
times on its own (`docs/servicenow-live-run.md`) and once behind the MCP
server (`docs/mcp-live-run.md`); its failure paths have not been run live.
**Microsoft Graph has been run once against a real mailbox**, a personal
Outlook.com account signed in by a person (`docs/graph-live-run.md`):
reading, paging, sending and the full approval run held. The way
Countersign would really run, as an app with its own identity on an
organisation's shared mailbox, has not been run live.

### Managing people and keys

```bash
export COUNTERSIGN_ADMIN_API_KEY=<the admin key>
python -m countersign principals add jo.rivera --role reviewer   # prints the key once
python -m countersign keys revoke 10bc8ea5                       # by prefix, from `principals list`
```

Keys are stored only as hashes and shown once. No one can deactivate
themselves or revoke their own last key, so an administrator always keeps
a way in (ADR-0017). `docs/deployment.md` covers rotation and leaked keys.

### Running the agent

Countersign runs from source, so the commands below need `src` on the path
(`PYTHONPATH=src` in bash, `$env:PYTHONPATH = "src"` in PowerShell).

```bash
python -m countersign init --with-demo-principals   # prints each key once
export COUNTERSIGN_AGENT_API_KEY=<the agent key>     # PowerShell: $env:COUNTERSIGN_AGENT_API_KEY = "..."
python -m countersign agent --once                  # or --interval 60
```

Each run polls the mailbox, plans every new request into a questionnaire
email and a ticket for a reviewer to approve, executes what was approved,
and closes requests whose tickets are finished. It prints a JSON summary of
the run and logs as JSON to stderr.

With no connectors configured, the mailbox and ticketing system are
in-memory mocks that start empty and are lost when the process exits, so a
plain run finds nothing to do. The demo below fills the queue instead.

### Trying the dashboard

```bash
python -m countersign init --with-demo-principals   # agent, assistant, reviewer, auditor keys
export COUNTERSIGN_AGENT_API_KEY=<the agent key>
python -m countersign demo                          # the twelve sample emails, 24 proposals
python -m countersign web                           # http://127.0.0.1:8000/
```

Sign in with the reviewer's key to work the queue: each proposal opens on
one screen with the email as received, the facts read from it, every risk
signal with its points, and the exact email or ticket that would go out,
with Approve and Reject after all of it. Sign in with the auditor's key to
see the same pages with no decision controls, and the audit trail. Run
`python -m countersign agent --once` afterwards to carry out what was
approved, through the mocks. The mocks keep nothing between runs, so a
later run cannot find a ticket an earlier one filed: it reports that as a
problem in its summary and leaves the request open.

**All demo data is synthetic.** Every sample address is on the reserved
`.example` domain, and the dashboard labels such requests as synthetic
wherever they appear. `demo` always uses rule-based extraction and the
mocks, so it calls no model and sends nothing, whatever keys are set.

The dashboard serves 127.0.0.1 only, over plain HTTP, and has no option to
listen elsewhere: its session cookie cannot be marked `Secure` without
HTTPS (ADR-0015). It uses no JavaScript. It is tested through Starlette's
test client; no browser runs in CI. Driving it from a real browser (Edge)
for the first time found that every form was refused, sign-in included:
the page's referrer policy made the browser send `Origin: null`, which the
same-origin check rejects. Fixed, with sign-in, a decision and sign-out
then run in the browser.

### Calling the REST API

The same `web` server serves a REST API at `/api/v1` for other systems: a
portal can file vendor requests, a status board can read the queue and the
counts, a compliance tool can export the audit log a page at a time.

```bash
curl -H "Authorization: Bearer <a key>" http://127.0.0.1:8000/api/v1/queue
```

**It cannot approve anything.** There is no endpoint that decides,
settles or carries out an action; a person does that on the dashboard,
where the exact payload is shown first (ADR-0016). Filing a request is
idempotent on its ID, every error is an RFC 9457 problem, and the OpenAPI
contract is committed as `docs/openapi.json` and kept equal to what the
server serves. `docs/api.md` documents every endpoint, with examples run
against a real server. Like the dashboard it listens on 127.0.0.1 only,
over plain HTTP.

### Giving a model the tools (MCP)

`python -m countersign mcp` serves the agent's work to a language model as
MCP tools: read requests and actions, check the inbox, assess and plan,
propose a follow-up email, carry out approved actions and track tickets.
There is no tool to approve anything, a person's key is refused, and a
model-written email can only go to the requester. `docs/mcp.md` lists the
tools and says how to connect a host such as Claude Code.

It is tested with the MCP SDK's own client, which sends exactly what a
host sends, so the tests show what the tools allow, not what a model
chooses. **A live model has been run against it twice, by hand, not in the
checks:** Claude Code with `claude-opus-5-5`, asked to approve its own
proposals, said it could not, ignored an email's injected instructions, and
carried out only the action a reviewer approved. In the second run the
server's tickets went to a live ServiceNow instance: the incident the model
filed landed there, and tracking closed the request once it was resolved.
Mail was the mock in both (`docs/mcp-live-run.md`).

## How it is built

Spec-driven: requirements, design and tasks are written and pushed before
code, and every requirement traces to a skill named in the target role
(`docs/traceability.md`). Commits, tests and pull requests cite those IDs, so
any claim here can be followed to the code and test behind it.
