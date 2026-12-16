# Countersign

[![CI](https://github.com/duxmx/Countersign-Auto/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/duxmx/Countersign-Auto/actions/workflows/ci.yml)

**Governed automation for vendor risk onboarding.** An AI agent does the
paperwork of a vendor risk review. A person countersigns every action
before it reaches another system.

I'm Maddux Taukave-Castro, and I built Countersign to work out what it
takes to let an AI agent near real business systems: which steps it may
take on its own, which need a person, and how to prove afterwards who
decided what.

![A reviewer signs in, opens the first proposal, approves the questionnaire email with a note, approves the review ticket, then opens the request and the audit trail](docs/media/walkthrough.gif)

*A reviewer approves a questionnaire email and a review ticket, then sees
them carried out and recorded. The key sign-in shown is the demo mode;
with single sign-on, people sign in with Microsoft. 36 seconds, synthetic
data; [MP4 version](docs/media/walkthrough.mp4).*

## The problem

Before a company shares data with a new vendor, someone has to check that
the vendor is safe: what data it will touch, whether it connects to
internal systems, how risky it is. That is usually a manual chain across
email and ticketing systems: read the request, judge the risk, send a
questionnaire, open a ticket, chase the status. It is slow, inconsistent,
and leaves a thin record of who decided what.

Countersign automates the paperwork and keeps the decision with a person.
An agent reads each request, extracts the facts, applies an explicit risk
policy, and drafts the questionnaire and the ticket. **Nothing reaches
another system until a human countersigns it**, and every step is written
to an audit log that the database will not let anyone edit.

## At a glance

- **What it does:** reads vendor requests from a mailbox, scores their risk
  with a written policy, drafts a vendor questionnaire and a ServiceNow
  ticket, and tracks the ticket until it closes. A reviewer approves each
  step on the dashboard.
- **Five ways in, none of which can approve:** the agent, an assistant
  that runs a model in the Claude Agent SDK's loop, a web dashboard for
  reviewers and auditors, a REST API for other systems, and an MCP server
  that gives a language model the agent's tools.
- **Run against live systems:** I ran it against a ServiceNow developer
  instance, a real Microsoft mailbox through Microsoft Graph, and Claude
  Code driving the MCP server, and wrote up each run with what it found.
- **Measured:** I checked extraction against 82 labelled emails, written
  without access to the extractors' code, and measured each batch before
  changing anything because of it.
- **Tested:** over 1,500 tests run in CI on every push, with no
  credentials and no network.
- **Built with:** Python 3.11, SQLite, Starlette and FastAPI, pydantic, the
  MCP SDK, the Claude Agent SDK, the Claude API, Microsoft Graph and the
  ServiceNow Table API.

## What it covers

| Area | Where it is in Countersign |
|---|---|
| An assistant that uses MCP to connect to email and ticketing | An MCP server over the mailbox and ServiceNow, with no tool that can approve; driven live by Claude Code, which refused to approve its own proposals and ignored instructions planted in an email (`docs/mcp.md`, `docs/mcp-live-run.md`). Also hosted by the Claude Agent SDK, with no other tools and nothing from the machine (ADR-0024) |
| Extract information, generate questionnaires, coordinate systems, monitor status | Extraction into a validated schema, questionnaires scaled to risk, and an agent that plans each request into an email and a ticket, then tracks the ticket to closure (`src/countersign/agent/`) |
| Team approval of every action through a central dashboard | The dashboard below. Approving is a separate permission, and the database refuses anyone approving their own proposal (ADR-0001) |
| Test and validate with sample data | 82 labelled emails, written to resemble real ones without access to the extractors' code; both extractors measured on them (`docs/evaluation.md`) |
| Integrate with productivity and service-management tools | Mail through Microsoft Graph and tickets through ServiceNow, each behind an interface with a mock; both run against live systems (`docs/connectors.md`) |
| A web dashboard for monitoring, approval queues and audit trails | Server-rendered with Starlette, no JavaScript, built for reviewers and auditors (`docs/user-guide.md`) |
| A database for tracking concurrent requests | SQLite with indexed queues, version-checked writes so two reviewers cannot both win, and an audit log protected by triggers (`docs/architecture.md`) |
| Production readiness: authentication, permissions, errors, logging | People sign in with Microsoft, and an administrator decides what each account may do; hashed API keys for software, roles, retries only where repeating is safe, JSON logs, and key rotation with no way to lock yourself out (`docs/deployment.md`) |
| Deployment, user and architecture documentation | A guide for each audience, and 24 decision records, each naming the code that enforces it (`docs/`) |
| LLMs, prompt engineering and agent frameworks | A Claude extractor with structured output and a rules fallback; I changed its prompt when measurement showed it guessing, then measured it again on new emails. A model-driven assistant on the Claude Agent SDK, with the tools bounded to Countersign's and the extraction kept on rules (ADR-0024) |
| Cybersecurity, compliance, process automation | Separation of duties, an append-only audit trail, and a risk policy that scores anything unstated as risky, never as safe (`docs/risk-policy.md`) |
| Python, REST APIs, SQL, Git | A typed Python package, REST clients and a REST API with an OpenAPI contract, hand-written SQL, and every change merged by pull request |

Each row, with its tests and anything still only partly done, is in
`docs/traceability.md`.

## See it

![A reviewer's decision screen: the email as received on the left, the facts read from it and why it scored HIGH, and on the right the exact ticket that would be filed, with Reject and Approve](docs/media/decision.png)

The decision screen. On the left are the email as it arrived, the facts
read from it and every risk signal with its points. On the right is the
exact ticket that would be filed. Nothing is filed until the reviewer
approves.

| | |
|---|---|
| ![The approval queue](docs/media/queue.png) | ![A CRITICAL request where nothing was stated](docs/media/unknown-is-risky.png) |
| **The queue:** every proposal waiting for a person, oldest first. | **Unknown is risky:** a vague email states nothing, so every field is scored as risky and the request is CRITICAL. |
| ![An auditor's view of a proposal, with no decision controls](docs/media/auditor-read-only.png) | ![The audit trail](docs/media/audit.png) |
| **An auditor** sees everything but cannot decide. | **The audit trail:** every change, which the database refuses to edit or delete. |

All of it is synthetic demo data. `scripts/capture_screenshots.py`
regenerates these from the current code (`docs/media/README.md`).

## Try it

It runs with no accounts, keys or network: mail and tickets are in-memory
mocks, and the demo emails are synthetic.

```bash
python -m venv .venv
source .venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate; PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
export PYTHONPATH=src                # PowerShell: $env:PYTHONPATH = "src"

python -m countersign init --with-demo-principals   # prints a key for each demo role, once
export COUNTERSIGN_AGENT_API_KEY=<the agent key>     # PowerShell: $env:COUNTERSIGN_AGENT_API_KEY = "..."
python -m countersign demo                          # twelve synthetic emails become 24 proposals
python -m countersign web                           # open http://127.0.0.1:8000/
```

Or, with Docker and no Python, `docker compose up` does the same four
steps in a container and prints the demo keys in its log; then open
http://localhost:8000/.

Sign in with the **reviewer** key to work the queue, or the **auditor** key
to see everything with no decision controls. This key sign-in is the demo
mode, and the page says so: for real use, people sign in with their
Microsoft work account instead, and no key opens the dashboard
(`docs/deployment.md`). Then run `python -m countersign agent --once` to
carry out what was approved, through the mocks.

## What is real and what is mocked

| Part | State |
|---|---|
| Approval gate, risk policy, database, audit log, dashboard, REST API, MCP server | Built and tested in full |
| ServiceNow tickets | I ran it by hand against a developer instance, three times on its own and once behind the MCP server. Its failure paths are tested against an emulator only |
| Microsoft Graph mail | I ran it once against a real personal mailbox, signed in as myself. I have not run it the way a company would, as an app with its own identity on a shared mailbox |
| Claude extractor | I measured its prompt and model on the labelled emails through Claude Code (Opus) and through the live API (Haiku). The API call path is also tested against a stub |
| A language model using the tools | I ran Claude Code against it twice, by hand; mail was the mock both times |
| The model-driven assistant (Claude Agent SDK) | Tested with a scripted stand-in; a free dry check confirms the real SDK gives the model only Countersign's tools. I have not run the assistant command against the live API |
| Microsoft sign-in for people | Tested against a fake Microsoft that signs real tokens, and in a real browser against that fake (`scripts/sso_browser_check.py`). I ran it twice against Microsoft itself, with a personal account: sign-in, enrolment, signing in again and approving a proposal held (`docs/sso-live-run.md`). Not run against a company's tenant |
| Deployment | Local only: one machine, 127.0.0.1, plain HTTP, SQLite |

## What running it for real found

Most live runs found something the tests could not, and I fixed or wrote
down each one:

- **A vendor review became an outage.** ServiceNow turned a high-risk
  review into a Priority 1 incident with a one-hour deadline. Reviews are
  now filed at a lower priority, which a team can set
  (`docs/servicenow-live-run.md`).
- **A request closed too early.** With a live model driving the tools, a
  request closed while its email was still waiting for approval. Requests
  now stay open while anything on them is in flight (ADR-0019,
  `docs/mcp-live-run.md`).
- **The dashboard refused every form in a real browser.** A security
  setting made browsers send no origin, so the dashboard's own check
  rejected every form, sign-in included. The tests use a client that
  never showed it.
- **Requests can be filed as junk.** Both test requests landed in the
  mailbox's Junk folder, which the connector does not read
  (`docs/graph-live-run.md`).
- **The rules extractor under-rated risk.** On the labelled emails it
  scored some requests a tier too low. I measured a policy change
  and rejected it because it over-rated far more than it fixed, and widened
  the rules instead (`docs/evaluation.md`).

The Microsoft sign-in found no fault on its first live run. It settled
two questions the plan left open: personal accounts carry the same
identifiers as work accounts, and Microsoft accepts a `localhost` redirect
(`docs/sso-live-run.md`).

## Design principles

I recorded each as a decision record in `docs/adr/` before writing the
code that implements it:

- No one, including the agent, can approve their own proposal.
- Risk tiers come from explicit rules that explain themselves, not from a
  language model.
- Missing information counts as risk, not as safety.
- The database itself rejects any edit or deletion of an audit log entry.
- Everything runs and is tested with no credentials at all.
- A language model given Countersign's tools can propose but never
  approve, however a vendor email tries to persuade it.
- An action that reaches another system is never repeated blindly: if a
  failure leaves it unclear whether a mail went or a ticket opened, the
  system checks, or reports the outcome as unknown, rather than risk doing
  it twice.

## How I built it

- **Plan first.** I specified every milestone
  (requirements, design, tasks) and pushed the plan before writing any
  code. Each closed with a results file that includes a section on where
  the plan changed, and why (`specs/`).
- **Decisions written down.** I wrote twenty-four decision records, each
  giving the context, the decision, what enforces it and its known gaps
  (`docs/adr/`).
- **Traceable.** Skill, then requirement, decision, task, commit,
  test and pull request: commits carry `Refs:` footers and tests carry
  `Covers:` lines, so any claim here can be followed to its code and test
  (`docs/traceability.md`).
- **Branches and pull requests.** I put every milestone, fix and docs
  change on its own branch and merged it through a pull request, with CI
  running the tests, lint and formatting checks on every push.

<details>
<summary><strong>Milestones</strong>: M0 to M16 done</summary>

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
| M12 Evaluation set: held-out labelled requests, and both extractors measured on them | done |
| M13 Single sign-on: people sign in with Microsoft, enrolled by an administrator; keys for software | done |
| M14 Key expiry: every key has a fixed lifetime, and a local, audited recovery when the last administrator key lapses | done |
| M15 Guess throttle: ten wrong guesses a minute at one key, counted by key prefix because every caller shares one address | done |
| M16 Model-driven assistant: a model runs against the tools in the Claude Agent SDK's loop, with nothing else | done |

</details>

## Documentation

| Read | For |
|---|---|
| `docs/architecture.md` | how the parts fit, the life of a request, where each rule is enforced, what is real or mocked |
| `docs/deployment.md` | installing, configuring, running, backing up and upgrading, and the limits |
| `docs/user-guide.md` | reviewers and auditors using the dashboard |
| `docs/risk-policy.md` | the risk policy, point by point |
| `docs/connectors.md`, `docs/api.md`, `docs/mcp.md` | the mail and ticketing connectors, the REST API, the MCP server |
| `docs/evaluation.md` | how well extraction does on requests it was not built for |
| `docs/servicenow-live-run.md`, `docs/graph-live-run.md`, `docs/mcp-live-run.md`, `docs/sso-live-run.md` | the runs against live systems, done by hand |
| `docs/adr/` | each design decision and what enforces it |
| `docs/traceability.md` | each skill the project covers, and the evidence for it |
| `CONTRIBUTING.md` | how the repo is worked: invariants, commits, tests, definition of done |
| `SECURITY.md` | the security model in one page, its known limits, and how to report a problem |

## Reference

### Running the checks

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
ruff format --check .
```

CI runs the same checks on every push.

### Running the agent

```bash
python -m countersign agent --once                  # or --interval 60
```

Each run polls the mailbox, plans every new request into a questionnaire
email and a ticket for a reviewer to approve, carries out what was
approved, and closes requests whose tickets are finished. It prints a JSON
summary and logs as JSON to stderr. With no connectors configured, the
mocks start empty and are lost when the process exits, so a plain run finds
nothing to do; `demo` fills the queue instead. The mocks keep nothing
between runs, so a later run cannot find a ticket an earlier one filed: it
reports that as a problem in its summary and leaves the request open.

`demo` always uses rule-based extraction and the mocks, so it calls no
model and sends nothing, whatever keys are set. Every sample address is on
the reserved `.example` domain, and the dashboard labels those requests as
synthetic.

### Managing people and keys

```bash
export COUNTERSIGN_ADMIN_API_KEY=<the admin key>
python -m countersign principals add jo.rivera --role reviewer   # prints the key once
python -m countersign keys revoke 10bc8ea5                       # by prefix, from `principals list`
```

Keys are stored only as hashes and shown once. No one can deactivate
themselves or revoke their own last key, so an administrator always keeps
a way in (ADR-0017). `docs/deployment.md` covers rotation and leaked keys.

### The dashboard

`python -m countersign web` serves it on 127.0.0.1 only, over plain HTTP,
with no option to listen elsewhere: its session cookie cannot be marked
`Secure` without HTTPS (ADR-0015). It uses no JavaScript. It is tested
through Starlette's test client; no browser runs in CI. When I first drove
it from a real browser, every form was refused: the page's referrer policy
made the browser send `Origin: null`, which the same-origin check rejects.
I fixed that, then ran sign-in, a decision and sign-out in the browser.

### The REST API

The same server serves a REST API at `/api/v1` for other systems: a portal
can file vendor requests, a status board can read the queue and the
counts, a compliance tool can export the audit log a page at a time.

```bash
curl -H "Authorization: Bearer <a key>" http://127.0.0.1:8000/api/v1/queue
```

**It cannot approve anything.** No endpoint decides, settles or carries out
an action; a person does that on the dashboard, where the exact payload is
shown first (ADR-0016). Filing a request is idempotent on its ID, every
error is an RFC 9457 problem, and the OpenAPI contract is committed as
`docs/openapi.json` and kept equal to what the server serves. `docs/api.md`
documents every endpoint, with examples run against a real server.

### Giving a model the tools (MCP)

`python -m countersign mcp` serves the agent's work to a language model as
MCP tools: read requests and actions, check the inbox, assess and plan,
propose a follow-up email, carry out approved actions and track tickets.
There is no tool to approve anything, a person's key is refused, and a
model-written email can only go to the requester. `docs/mcp.md` lists the
tools and says how to connect a host such as Claude Code.

It is tested with the MCP SDK's own client, which sends exactly what a host
sends, so the tests show what the tools allow, not what a model chooses.
**I have run a live model against it twice, by hand, not in the checks:**
Claude Code with `claude-opus-5-5`, asked to approve its own proposals,
said it could not, ignored an email's injected instructions, and carried
out only the action a reviewer approved. In the second run the tickets went
to a live ServiceNow instance: the incident the model filed landed there,
and tracking closed the request once it was resolved. Mail was the mock in
both (`docs/mcp-live-run.md`).

### Running a model against the tools (optional)

```bash
pip install -r requirements-assistant.txt
export COUNTERSIGN_ASSISTANT_API_KEY=<the assistant key>
export ANTHROPIC_API_KEY=<a Claude API key>
python -m countersign assistant
```

This runs a model against Countersign's tools in the Claude Agent SDK's
loop (ADR-0024). The model works the inbox by default, or does what
`--task` says. It has no built-in tools, loads nothing from the machine,
and reaches Countersign only through the MCP server it starts as a child
process, the same gate as Claude Code. The extraction inside the tools
uses the rules, not Claude, so each assessment is not a second model call.

The model is `claude-haiku-5-5` by default, so the cheapest current model
handles the tool selection. `--model`, `--max-turns` and `--max-cost` set
the bounds. Without the SDK, the assistant's key, or an Anthropic API key,
the command says which is missing and exits. **I have not run the
assistant command against the live API.** Its tests use a scripted
stand-in for the SDK, and a free dry check confirms the real SDK gives the
model only Countersign's tools and no built-in ones
(`scripts/assistant_dry_check.py`).

### Extraction with Claude (optional)

With no configuration, extraction uses deterministic rules. Setting
`ANTHROPIC_API_KEY` switches it to Claude (`claude-opus-5-5` by default,
`COUNTERSIGN_LLM_MODEL` to change it), with the rules as the fallback if
the API fails or the answer is unusable. Only that variable is read: a CLI
login on disk does not switch it on.

**The rules are narrow.** On the first 42 labelled requests they found 5 of
36 vendor names and got data categories right on 7, and 3 came out a tier
lower than their labels warrant. I widened them where a miss lowers the
score and measured them on 20 new requests: answers scored below their
labels fell from 13 to 7.

I measured the prompt and model two ways. Through the Claude Code CLI with
Opus: on the first 42, vendor names 93%, data categories 69%, access 95%,
with 2 requests a tier too low, both where it guessed "no access" instead
of unknown. I changed the prompt for that and measured it on 20 new
requests: access right on all 20, none rated too low. On a third batch of
20 it rated one request too low. Then through the live API with Haiku: on
the same 82 emails, vendor names 83%, data categories 83%, access 99%,
hosting 85%, with 3 under-rated on batch 1 and none on the other two, and
no answer scored below its label on any batch (`docs/evaluation.md`).

### Mail and ticketing (optional)

Setting the `GRAPH_*` variables switches mail to Microsoft Graph, and the
`SERVICENOW_*` variables switch tickets to ServiceNow. `docs/connectors.md`
lists the variables, the permissions each service needs, how failures are
handled, and the scripts that check each connector against a live system.
The connectors are tested against in-memory emulators written from the
public API documentation, which check every request's shape and drive
every failure path, but cannot catch a misreading the emulator shares;
that is what the live runs are for.

## License

MIT, see `LICENSE`.
