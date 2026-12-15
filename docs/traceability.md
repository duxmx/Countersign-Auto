# Traceability

Every engineering decision in this repo traces back to a line in the target
posting: the Agentic AI & Enterprise Workflow Automation Intern role
(requisition R1609336). Each relevant line has a permanent ID below, and the
matrix records the evidence in the repo that demonstrates it.

The chain a reviewer can follow:

```
JD-xx (posting line)
  -> M<n>-REQ-<nn>   requirement, specs/m<n>-*/requirements.md
    -> ADR-<nnnn>    decision, docs/adr/
      -> M<n>-T<nn>  task, specs/m<n>-*/tasks.md
        -> commit    "Refs: M<n>-REQ-<nn>, M<n>-T<nn>"
          -> test    docstring "Covers: M<n>-REQ-<nn>"
            -> PR    and specs/m<n>-*/results.md
```

## Rules

- IDs are permanent. Never renumbered, never reused.
- Status changes only with evidence: a passing test or a file a reviewer can
  open, named in the Evidence column. "planned" and "partial" are honest
  states.

## Posting lines

| ID | Posting text (abridged) |
|---|---|
| JD-S1 | The assistant uses MCP to connect to email, ticketing and IT service management systems |
| JD-S2 | Extracts information, generates questionnaires, coordinates across systems and monitors status |
| JD-S3 | Team members approve every proposed action through a central dashboard |
| JD-R1 | Test and validate email extraction, questionnaire logic and database operations using historical sample data |
| JD-R2 | Integrate the agent with enterprise productivity and service-management tools |
| JD-R3 | Build a web dashboard (e.g. Streamlit) for request monitoring, approval queues and audit trails |
| JD-R4 | Implement and index the database used for tracking concurrent requests |
| JD-R5 | Production readiness: authentication, permissions, error handling, logging and monitoring |
| JD-R6 | Deployment guides, user documentation and technical architecture documentation |
| JD-Q1 | Python (functions, classes, data structures) |
| JD-Q2 | REST APIs, HTTP requests and JSON |
| JD-Q3 | SQL basics and relational databases |
| JD-Q4 | Git (commits, branches, pull requests) |
| JD-Q5 | Clear written communication and strong documentation habits |
| JD-P1 | LLMs, prompt engineering or agentic systems |
| JD-P2 | MCP or agent frameworks (e.g. Claude Agent SDK, LangGraph) |
| JD-P3 | Web frameworks or dashboarding tools |
| JD-P4 | Cybersecurity, compliance or process automation |
| JD-P5 | Systems thinking; comfort where requirements change |

## Matrix

| ID | Status | Evidence | Milestone |
|---|---|---|---|
| JD-S1 | partial | an MCP server gives a model the assistant's tools over the mailbox and ticketing system, behind the approval gate (`src/countersign/mcp/`, ADR-0013, `docs/mcp.md`); tested with the MCP SDK's client in process and over stdio (`tests/test_mcp_server.py`, `tests/test_mcp_stdio.py`). Driven by a live model twice, by hand, with Claude Code as the host (`docs/mcp-live-run.md`). In the second run the ticketing behind the tools was a live ServiceNow instance: the model filed an approved incident through `execute_action`, and `track_tickets` read its resolution back and closed the request. Partial because email over MCP has only met the mock mailbox (the Graph connector has never run against a live tenant), and the checks themselves run no model | M7 |
| JD-S2 | done | extraction into a validated schema (`src/countersign/extraction/`); questionnaires generated per tier and facts (`src/countersign/risk/questionnaire.py`); coordination across systems: an agent that polls mail, plans each request into an email and a ticket, executes what a reviewer approved and tracks the tickets until they close (`src/countersign/agent/`, `tests/test_agent_run.py`); status monitoring of ticket state against ServiceNow (`test_tracking_reads_servicenow_state`). Mail and ticketing are mocks or emulators in every test; the plan, approve, file and track loop was also run by hand, three times, against a ServiceNow developer instance (`docs/servicenow-live-run.md`) | M3, M4, M6 |
| JD-S3 | done | approval is a separate permission no proposing role holds (`auth/permissions.py`), self-approval refused (`test_proposer_cannot_approve_own_proposal_even_with_both_permissions`); nothing reaches mail or ticketing without an approval, and what is sent is exactly what was approved, at most once (ADR-0012, `test_nothing_is_sent_until_a_reviewer_approves`, `test_two_executors_one_send`). Team members approve in the dashboard's decision screen, which shows the request, facts, signals and exact payload before the controls and records the decision at the version shown (`src/countersign/web/`, `test_the_screen_shows_everything_before_the_controls`, `test_a_stale_decision_is_refused_and_changes_nothing`, `test_a_reviewer_cannot_decide_their_own_proposal`) | M2, M6, M8 |
| JD-R1 | partial | CI runs the suite on every push (`.github/workflows/ci.yml`); database operations validated by `tests/test_db_*.py`; questionnaire logic validated by `tests/test_risk_questionnaire.py`, and the twelve demo emails scored end to end against hand-computed tiers (`test_sample_emails_get_their_expected_tiers`). Extraction validated two ways: against the twelve demo emails, which the rules match by design (`test_heuristic_matches_every_label`), and against 42 held-out requests written and labelled from a guide without access to the extractors' code, labelled twice and committed before any extractor ran on them (`evaluation/`). There the rules get vendor names right on 26% and data categories on 17%, and 3 requests come out a tier lower than their labels warrant; the figures are floors in `tests/test_evaluation.py` and explained in `docs/evaluation.md`. Partial because the data is synthetic, not historical, and the Claude extractor has not been run on the set | every milestone; M12 |
| JD-R2 | partial | mail through Microsoft Graph and tickets through the ServiceNow Table API (`src/countersign/connectors/`), each behind an interface with a mock chosen when credentials are absent; inbox polling into requests (`operations.poll_inbox`). Tested against in-memory emulators written from the public documentation (`tests/fakes/`). ServiceNow also run by hand, three times, against a developer instance on the Brazil release: filing, every field kept, the key lookup, reading state, the caller (both the requester matched by email and the integration user) and the full approval run held, and the live work found four faults, since fixed: a refusal's reason dropped, no caller, a vendor review filed at outage priority, and ticket keys that repeated across databases (`scripts/servicenow_live_check.py`, `docs/servicenow-live-run.md`). Run once more with a live model driving it through the MCP server (`docs/mcp-live-run.md`). Graph never run against a live tenant, and no failure path run live | M5 |
| JD-R3 | done | a server-rendered dashboard (`src/countersign/web/`, ADR-0014): an approval queue, oldest first, with unknown outcomes apart (`tests/test_web_queue.py`); request monitoring by status and tier with each request's history (`test_the_counts_match_the_database`, `test_the_request_page_shows_its_own_history_only`); the audit trail newest first, paged and filterable by record (`tests/test_web_requests.py`); a reviewer closes a stuck request by hand, with a reason, once nothing on it is in flight (ADR-0018, `tests/test_web_close.py`). Built with Starlette rather than the posting's example, Streamlit, for the reasons in ADR-0014. Tested through Starlette's test client; no browser runs in CI | M8, M11 |
| JD-R4 | done | `src/countersign/db/`: indexed approval queue (`test_queue_query_uses_index_without_sort`), version-checked concurrent writes (`test_two_reviewers_race_and_exactly_one_wins`), idempotent ingestion; the dashboard's monitoring counts and audit pages each read an index without sorting (`test_the_counts_use_their_indexes`, `test_each_page_walks_an_index_without_sorting`) | M1, M8 |
| JD-R5 | partial | configuration with safe defaults (`config.py`), CI; authentication with hashed API keys and permission-guarded operations (`src/countersign/auth/`, `operations.py`, `test_operation_matrix`); principals and keys added, rotated and revoked from the command line under an administrator's key, with no way for anyone to take away their own access (ADR-0017, `tests/test_cli_admin.py`, `tests/test_key_management.py`); dashboard sessions held server-side and re-checked on every request, CSRF and origin checks, and a content security policy with no script source (ADR-0015, `tests/test_web_app.py`); error handling by failure kind with retries that never repeat an action blindly (`connectors/errors.py`, `connectors/http.py`, ADR-0011); recovery from a crash mid-call as an unknown outcome for a person to settle, from the command line or the dashboard (`test_a_stale_claim_becomes_unknown`, `test_settling_records_what_the_reviewer_found`); structured JSON logging with credential redaction (`logs.py`, `test_no_credential_reaches_the_log`); a command line that runs the agent with its own key, its run summary as JSON (`__main__.py`, `tests/test_cli.py`); monitoring of requests by status and tier and of the oldest waiting proposal in the dashboard and the API, and an unauthenticated health check (`db/monitor.py`, `GET /api/v1/health`); an API that checks the key before any input, caps bodies at 256 KiB and logs unexpected errors without revealing them (`src/countersign/api/`, `tests/test_api_app.py`). No HTTPS: the dashboard and the API serve 127.0.0.1 only | M2, M5, M6, M8, M9, M10 |
| JD-R6 | done | technical architecture: `docs/architecture.md` (components, request lifecycle, action state machine, tables, where each ADR is enforced, what is mocked) and the ADRs; deployment: `docs/deployment.md` (install, configuration, running, logs and monitoring, backup, upgrade, limits), every step followed on a fresh clone; user documentation: `docs/user-guide.md` (the dashboard for reviewers and auditors); also `docs/risk-policy.md`, `docs/connectors.md`, `docs/mcp.md`, `docs/api.md` and `docs/openapi.json` | M5 onward |
| JD-Q1 | done | a typed package across ten subpackages (`src/countersign/`): frozen dataclasses for every record (`db/models.py`), `StrEnum`s for roles, permissions and statuses (`auth/permissions.py`, `db/models.py`), `Protocol` interfaces with mock and live implementations (`connectors/base.py`, `extraction/pipeline.py`), a permission decorator built on `functools.wraps` (`operations.requires`), context managers for transactions (`db/connection.py`), pydantic models at every trust boundary; a pytest suite run on Python 3.11 and 3.13 in CI | every milestone |
| JD-Q2 | done | consuming: REST clients for the ServiceNow Table API and Microsoft Graph, JSON validated with pydantic, OAuth client-credentials and basic authentication, paging, `Retry-After` (`src/countersign/connectors/`), tested against emulators, with the ServiceNow client also run by hand against a live instance (`docs/servicenow-live-run.md`); serving: a REST API with bearer keys, status codes chosen per case (201 with `Location`, an idempotent 200 repeat, 409, 413, 422), RFC 9457 problem responses, keyset paging with `next` links and a committed OpenAPI 3.1 contract kept equal to the served one (`src/countersign/api/`, `docs/api.md`, `docs/openapi.json`, `tests/test_api_*.py`), also run with curl against a real server | M5 (consume), M9 (serve) |
| JD-Q3 | done | `src/countersign/db/migrations/0001_initial.sql` (keys, constraints, indexes, triggers), raw SQL in `src/countersign/db/`, `EXPLAIN QUERY PLAN` test | M1 |
| JD-Q4 | done | one branch per milestone, fix or docs change, each merged by pull request with a merge commit; commits in Conventional Commits form, nearly all carrying a `Refs:` footer to requirement, task or posting IDs; each milestone's plan committed and pushed before its code (ADR-0009), visible in `git log` as a `docs(specs): plan M<n>` commit ahead of the work | every milestone |
| JD-Q5 | done | thirteen milestone specs, each with requirements, design, tasks and results (`specs/`); nineteen ADRs that state context, decision, consequences, enforcing code and known gaps (`docs/adr/`); docs for each audience: architecture, deployment, a user guide, the risk policy, connectors, the REST API with a committed OpenAPI contract, and the MCP server (`docs/`); every pull request description says what changed, how it was checked and what is still missing | every milestone |
| JD-P1 | partial | Claude extractor with structured outputs, refusal handling and a narrow fallback (`extraction/llm.py`, `extraction/pipeline.py`); tested with a stubbed client, not against the live API | M3 |
| JD-P2 | done | the line asks for MCP or an agent framework. MCP: a server built on the official SDK, with typed tool schemas, tool annotations, structured results and protocol-level tests (`src/countersign/mcp/`, `tests/test_mcp_*.py`), driven by a live model with Claude Code as the host (`docs/mcp-live-run.md`). No agent framework is used; one is later work | M7 |
| JD-P3 | done | Starlette with Jinja templates and hand-written CSS: routes, forms, cookies, security headers, error pages, self-hosted fonts and no JavaScript (`src/countersign/web/`, ADR-0014, ADR-0015); FastAPI for the REST API, mounted in the same app, with pydantic validation, dependencies and a generated contract (`src/countersign/api/`, ADR-0016) | M8, M9 |
| JD-P4 | done | separation of duties (ADR-0001, ADR-0010), append-only audit trail (ADR-0004), deterministic vendor risk policy with written rationale (ADR-0005, ADR-0007, `docs/risk-policy.md`), a model tool surface on which an email written to manipulate the model cannot cause an approval or a send (ADR-0013, `test_an_email_written_to_manipulate_the_model_changes_nothing`) | M2, M4, M7, ADRs |
| JD-P5 | done | each of the thirteen `results.md` files has a "Where the plan changed, and why" section; plans changed on evidence, for example dropping planned approval endpoints because an HTTP decision shows the reviewer nothing (ADR-0016), choosing Starlette over the posting's Streamlit example (ADR-0014), closing ADR-0010's lockout gap when key management made it reachable (ADR-0017), fixing a ticket's wording after a live model run exposed it, and keeping a request open while its proposals are in flight after the run with live ServiceNow showed one closing with its email pending (ADR-0019, `docs/mcp-live-run.md`) | every milestone |
