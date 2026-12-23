# Architecture

How Countersign is put together: the parts, how a vendor request moves
through them, where each rule is enforced, and what is real or mocked. The
reasons behind each decision are in the ADRs (`docs/adr/`); this page
links to them rather than repeating them.

## The shape of it

Countersign is one Python package and one SQLite database file. Four
long-running entry points, and the administrator's commands, share that file, and every one of them reaches the data through the
same permission-checked operations layer:

```mermaid
flowchart LR
    subgraph outside[Other systems]
        mail[(Mailbox<br/>Microsoft Graph or mock)]
        tickets[(Ticketing<br/>ServiceNow or mock)]
    end
    subgraph entry[Entry points]
        agent[agent<br/>polls, plans, executes, tracks]
        assistant[assistant<br/>a model choosing its steps]
        web[web: dashboard<br/>people decide here]
        api[web: REST API /api/v1<br/>intake and reads]
        mcp[mcp<br/>tools for a language model]
    end
    ops[operations.py<br/>a permission check on every call]
    db[(SQLite<br/>constraints and triggers)]

    mail --> agent
    agent --> ops
    assistant -- "through mcp" --> mcp
    web --> ops
    api --> ops
    mcp --> ops
    ops --> db
    agent -- "only approved actions" --> mail
    agent -- "only approved actions" --> tickets
    mcp -- "only approved actions" --> mail
    mcp -- "only approved actions" --> tickets
```

| Entry point | Command | Used by | Key it runs under |
|---|---|---|---|
| Agent | `python -m countersign agent` | a scheduler | `COUNTERSIGN_AGENT_API_KEY`, agent role |
| Assistant | `python -m countersign assistant` | a person or scheduler | `COUNTERSIGN_ASSISTANT_API_KEY` and `ANTHROPIC_API_KEY`; the MCP server it starts runs under the assistant's key, agent role |
| Dashboard | `python -m countersign web` | reviewers, auditors, admins | the principal a person's Microsoft account is linked to; in the demo mode, the key they sign in with |
| REST API | served by `web` at `/api/v1` | other systems | a bearer key on every request |
| MCP server | `python -m countersign mcp` | a language model's host, or the assistant command | `COUNTERSIGN_ASSISTANT_API_KEY`, agent role |
| Key management and enrolment | `python -m countersign principals` and `keys` | an administrator | `COUNTERSIGN_ADMIN_API_KEY`, admin role |

The agent, the assistant and the MCP server are the three that call other
systems. None can approve anything: approval needs `action.decide`, which
only the reviewer role holds, and the database refuses a decision by the
principal who proposed the action. The assistant reaches Countersign only
through the MCP server it starts as a child process (ADR-0024), so it has
exactly the tools `docs/mcp.md` lists, none that can approve, and nothing
else: no files, no shell, no web.

People and software sign in differently (ADR-0020). With single sign-on
configured, a person signs in to the dashboard with Microsoft, and
Microsoft only says who they are: their account reaches a principal
through a link an administrator made with a one-time enrolment code, and
the role is the principal's. No key opens the dashboard then. Software (the
agent, the MCP server, other systems on the REST API) and the
administrator's commands use keys. Without single sign-on, people sign in
with a key, the demo mode.

## Layers

```
entry points      __main__.py, agent/runner.py, web/, api/, mcp/
operations        operations.py          one function per thing a principal can do
domain            extraction/, risk/, agent/drafts.py, agent/executor.py, agent/tracking.py
data              db/                    plain SQL, numbered migrations
outside world     connectors/            interfaces, mocks, live clients, retry helper
```

- **Entry points** parse input, call operations and render the result.
  They hold no rules of their own. Hiding a dashboard button from a role is
  a courtesy; the operation underneath refuses anyway.
- **Operations** (`operations.py`) are the only door to the data. Each is
  wrapped in `@requires(Permission...)`, which re-reads the principal from
  the database, so a deactivated principal or revoked key stops working at
  once. The grants live in one table in code, `auth/permissions.py`.
- **Domain** code does the work: reading an email into facts, scoring risk,
  drafting payloads, carrying out an approved action, following a ticket.
- **Data** code (`db/`) is plain SQL against SQLite. Every rule that must
  hold even if someone bypasses the Python is a constraint or a trigger in
  `db/migrations/`.
- **Connectors** (`connectors/`) hide each outside system behind an
  interface (`Mailbox`, `TicketSystem`) with an in-memory mock and a live
  client. `connectors/registry.py` picks one per service from the
  environment.

## The life of a request

Each step names the code that does it. Steps 1 to 4 and 6 to 7 are the
agent's run (`agent/runner.py`); step 5 is a person.

1. **Intake.** `operations.poll_inbox` stores each new email as a request,
   or the REST API's `POST /requests` stores one sent by another system.
   Both are idempotent on the source message ID: a repeat stores nothing
   new (ADR-0002).
2. **Extract.** `extraction/` reads the email into a `VendorFacts` schema:
   vendor, website, service, data categories, system access, hosting, and
   which of those the email did not state. Rules by default; Claude when
   `ANTHROPIC_API_KEY` is set, with the rules as the fallback.
   `extraction/grounding.py` then refuses any vendor name that does not
   appear in the email (ADR-0008). Each extraction is stored, never edited.
3. **Assess.** `risk/policy.py` scores the facts under a written, versioned
   policy and gives a tier from LOW to CRITICAL, with a reason for every
   point. Anything unstated is scored as risky (ADR-0005, ADR-0007,
   `docs/risk-policy.md`). `risk/questionnaire.py` picks questions for the
   vendor and for the requester, scaled to the tier.
4. **Plan.** `agent/drafts.py` drafts two proposals: the questionnaire
   email to the requester, and a review ticket. Both are stored as
   `pending` with their exact payload, and the request moves to
   `in_review`. Nothing has left the system.
5. **Countersign.** A reviewer opens each proposal on the dashboard, sees
   the email as received, the facts, every risk signal and the exact
   payload, and approves or rejects it. The decision is recorded at the
   version the reviewer saw (ADR-0003).
6. **Execute.** On its next run the agent carries out each approved action
   through the connectors (`agent/executor.py`, ADR-0012): it claims the
   action with a version-checked write, checks the stored payload again,
   sends exactly that payload, and records the outcome. A model connected
   through the MCP server can do this step too, for approved actions only.
7. **Track.** `agent/tracking.py` reads each filed ticket. When the
   security team resolves, closes or cancels it, the request closes, once
   no proposal on it is still in flight (ADR-0019).

## State

A request has three statuses; a proposed action has seven. The action
lifecycle below is the full list of allowed changes. A trigger in
migration 0005 refuses any other change, even from raw SQL.

```mermaid
stateDiagram-v2
    [*] --> pending: proposed
    pending --> approved: reviewer approves
    pending --> rejected: reviewer rejects
    approved --> executing: claimed by an executor
    executing --> executed: the other system confirmed it
    executing --> failed: the other system refused it
    executing --> approved: certainly not sent, try again later
    executing --> unknown: may have been sent
    unknown --> executed: a reviewer finds it happened
    unknown --> approved: a reviewer finds it did not
    rejected --> [*]
    executed --> [*]
    failed --> [*]
```

Requests go `received` (stored) to `in_review` (planned) to `closed`.
A request closes when its ticket is finished, or when a reviewer closes it
by hand with a reason. Either way it closes only once no proposal on it is
pending, approved, being carried out or of unknown outcome (ADR-0018,
ADR-0019); a finished ticket's request waits in review until then.
Nothing can be proposed for a closed request.

## Data

| Table | Holds | Can change? |
|---|---|---|
| `vendor_requests` | one row per email or API intake, unique on `source_message_id` | status, version-checked |
| `extractions` | each extraction of a request: the facts, which extractor and model ran, why it fell back, and any vendor name the grounding check refused | never: insert only |
| `assessments` | each risk assessment, with the policy version | never: insert only |
| `proposed_actions` | each email or ticket proposal, its payload, decision and outcome | status and outcome only, along the lifecycle above; payload, proposer and decider are fixed; never deleted |
| `principals` | each agent, person or system with a role | active flag only; name and role are fixed |
| `api_keys` | a SHA-256 hash and an 8-character prefix per key, never the key, and the expiry fixed at issue | revocation |
| `web_sessions` | dashboard sessions, stored as hashes of the cookie token | ending only |
| `installation` | one row: this database's random id, which ticket keys carry (ADR-0011) | never |
| `audit_log` | one entry per change, with who, what and when | never: triggers refuse update, delete and replace (ADR-0004) |

Where the table says never, a trigger in the database refuses the change.

Migrations are numbered SQL files applied in order when any process opens
the database (`db/connection.py`). A database newer than the code is
refused rather than used.

## Where the rules are enforced

Each rule is held at the lowest layer that can hold it, so a bug higher up
cannot break it.

| Rule | ADR | Held by |
|---|---|---|
| No principal approves its own proposal | 0001 | no role holds both `action.propose` and `action.decide` (`auth/permissions.py`, checked over every role by a test); under that, the `no_self_approval` CHECK in the database, whatever the role |
| Each email is stored once | 0002 | `UNIQUE` on `source_message_id` |
| No write overwrites a change it did not see | 0003 | every UPDATE names the version it read; a mismatch raises `ConflictError` |
| The audit log is append-only | 0004 | triggers refusing UPDATE, DELETE and REPLACE on `audit_log` |
| Risk tiers are policy, not model output | 0005 | `risk/policy.py`, a pure function of the facts and the policy version |
| Runs and tests with no credentials | 0006 | `config.py` defaults; `connectors/registry.py` picks mocks; the test suite clears every credential variable before each test |
| Unknown is risky | 0007 | the policy scores every unstated fact as risk, never as safe |
| No invented vendor names | 0008 | `extraction/grounding.py`, applied to every extractor's output on the way out |
| What is approved is what is executed, at most once | 0012 | the lifecycle trigger, the fixed-content trigger, and a committed claim before any outside call |
| No tool can countersign | 0013 | the MCP server has no deciding tool, and serves only an agent-role key |
| Dashboard sessions are server-side | 0015 | `auth/sessions.py`: hashed tokens, re-checked on every request with the key or link that started them and the principal |
| Signing in grants nothing; one account, one principal | 0020 | `auth/oidc.py` checks the ID token in full and returns only the account; `auth/identities.py` and unique indexes in the database allow one live link per account and per principal, and none to an agent |
| The API never countersigns | 0016 | `api/app.py` has no deciding route; a test pins the route set |
| A request closes by hand only with nothing in flight | 0018 | `operations.close_request` checks inside the close's transaction; `db/actions.propose_action` refuses a closed request |
| No principal takes away its own access | 0017 | `operations.revoke_key` and `operations.deactivate_principal` refuse it inside the write's transaction |
| Every key expires, and expiry cannot lock everyone out | 0022 | a `NOT NULL` expiry a trigger keeps fixed; `auth/principals.authenticate_key` refuses an expired key; `recover_admin_key` works only while no administrator key does |
| Wrong guesses at a key are throttled by its prefix | 0023 | `auth/throttle.py`: one in-memory counter for the dashboard's key sign-in and the API, the same for a real prefix and an invented one |
| The model-driven assistant runs only Countersign's tools | 0024 | `assistant.py`: no built-in tools, no machine configuration, one MCP server, tools denied without a prompt; `tests/test_assistant.py` and `scripts/assistant_dry_check.py` |

## Running several processes at once

The agent, the dashboard and the MCP server can run at the same time
against one database file. SQLite runs in WAL mode, so readers see the last
commit while a writer works; each write transaction takes the write lock up
front (`BEGIN IMMEDIATE`) and waits up to five seconds for it. Two
reviewers deciding the same action, or two executors claiming it, cannot
both win: the version check lets one through and refuses the other
(`test_two_reviewers_race_and_exactly_one_wins`, `test_two_executors_one_send`).

A SQLite connection belongs to the thread that opened it, so the web and
MCP servers open a connection per call rather than sharing one.

## Trust boundaries

Everything that comes from outside is untrusted, and is checked where it
comes in:

- **Email text** can be written by anyone, including to manipulate a model.
  It is never used to make a decision directly; the API and the MCP server
  return it in fields named `untrusted_subject` and `untrusted_body`.
- **Model output** (the Claude extractor) is validated against the pydantic
  schema, then the vendor name is checked against the email. An unusable
  answer falls back to the rules.
- **HTTP bodies** to the REST API are pydantic models that forbid unknown
  fields, behind a 256 KiB cap, after the key is checked.
- **Keys** are stored only as SHA-256 hashes; the raw key is shown once, at
  issue (ADR-0010).

## When another system fails

Connector errors say what they imply about the world, and the executor
acts on that (ADR-0011, ADR-0012):

| What the connector reports | The action becomes | Because |
|---|---|---|
| success | `executed` | it happened; the result, such as a ticket number, is kept |
| the service refused | `failed` | repeating will not help |
| the service stayed unavailable through every retry | `approved` | it certainly did not happen; the next run tries again |
| the outcome cannot be known | `unknown` | it may have happened; a reviewer checks and settles it |

Calls are retried only where a repeat cannot cause a second send
(`retry.py`, `connectors/http.py`). A claim left behind by a crash becomes
`unknown` after 15 minutes, for a person to settle, rather than being run
again blindly.

## What is real and what is mocked

| Part | State |
|---|---|
| Database, permissions, policy, agent, dashboard, REST API, MCP server | real, and covered by the test suite |
| Microsoft sign-in for people | written from Microsoft's public documentation; tested against a fake Microsoft that signs real RS256 tokens, and in a real browser against that fake (`scripts/sso_browser_check.py`); run twice by hand against Microsoft itself with a personal account, through sign-in, enrolment, a returning sign-in and an approval (`docs/sso-live-run.md`); never run against a company's tenant |
| Microsoft Graph and ServiceNow clients | written from the public API documentation and tested against in-memory emulators; ServiceNow also run by hand against a developer instance, three times on its own and once through the MCP server (`docs/servicenow-live-run.md`, `docs/mcp-live-run.md`); Graph run once by hand against a personal Outlook.com mailbox as a signed-in person (`docs/graph-live-run.md`), its app-only sign-in and a shared mailbox never run live |
| Rules extractor | covered by the test suite; measured on 42 held-out requests, where it misses much, and after a change on 20 more (`docs/evaluation.md`) |
| Claude extractor | the API path tested with a stubbed client, and run once against the live API with Haiku on all three batches (`scripts/evaluate_claude_api.py`); its prompt and model also measured through the Claude Code CLI with Opus, one run per prompt and batch (`docs/evaluation.md`) |
| A model using the MCP server | run twice by hand with Claude Code as the host, the second time with live ServiceNow behind it (`docs/mcp-live-run.md`); no model runs in the tests |
| The model-driven assistant (Claude Agent SDK) | tested with a scripted stand-in for the SDK's `query`; the options checked against the real SDK's fields; a free dry check confirms the real SDK gives the model only Countersign's tools and no built-in ones (`tests/test_assistant.py`, `scripts/assistant_dry_check.py`); no model has been run through it |
| Demo data | twelve synthetic emails on the reserved `.example` domain |
| Evaluation set | 42 synthetic requests, held out from the extractors' development (`evaluation/`) |

## Technology

| Choice | Used for | Why |
|---|---|---|
| Python 3.11+ | everything | tested on 3.11 and 3.13 in CI |
| SQLite | the database | one file and no server, with the constraints and triggers the rules need; PostgreSQL is listed as later work |
| pydantic | anything crossing a trust boundary | model output, HTTP bodies, stored payloads |
| Anthropic SDK | the optional Claude extractor | structured output into the same schema the rules produce |
| httpx2 | the live connectors | timeouts, and a transport the emulators plug into |
| MCP SDK | the model tool surface | the official SDK (ADR-0013) |
| Claude Agent SDK | the model-driven assistant (optional) | a model in a loop with only Countersign's tools (ADR-0024) |
| Starlette and Jinja | the dashboard | server-rendered, no JavaScript (ADR-0014, ADR-0015) |
| FastAPI | the REST API | validation and a generated OpenAPI contract (ADR-0016) |
| pytest, ruff, GitHub Actions | checks | every push runs the suite and lint |
