# M9: REST API - Results

Written 2026-12-13, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M9-REQ-01 Authentication and permissions | yes | `api/app.py` (`acting`); `test_every_way_a_key_fails_gets_the_same_401`, `test_a_key_revoked_between_requests_is_refused_on_the_next`, `test_a_dashboard_session_grants_nothing`, `test_the_key_is_checked_before_the_input`, and `test_each_role_gets_what_the_table_grants` over every endpoint and role |
| M9-REQ-02 Reading the workflow | yes | `test_requests_in_one_status_are_listed_oldest_first`, `test_a_request_reads_as_the_mcp_server_returns_it`, `test_an_action_carries_its_exact_payload`, `test_actions_and_the_queue_are_oldest_first`, `test_monitor_reports_the_dashboards_counts`, `test_a_limit_is_kept_between_1_and_200`, `test_a_missing_record_is_404` |
| M9-REQ-03 Audit export | yes | `test_the_audit_log_is_newest_first`, `test_paging_neither_skips_nor_repeats_while_entries_are_written`, `test_the_last_page_has_no_next`, `test_the_audit_log_filters_to_one_record`, `test_outside_text_in_an_audit_entry_is_named`, `test_a_bad_audit_filter_is_refused` |
| M9-REQ-04 Taking a request in | yes | `test_a_new_request_is_201_with_its_location`, `test_the_same_request_again_is_200_and_writes_nothing`, `test_the_same_id_with_other_content_is_409_and_changes_nothing`, `test_the_received_time_is_stored_in_utc`, `test_a_time_without_a_zone_is_refused`, `test_a_request_taken_in_joins_the_same_workflow` |
| M9-REQ-05 No countersigning over HTTP | yes | ADR-0016; `test_the_api_serves_exactly_the_planned_routes`, `test_no_key_can_move_an_action_through_the_api` |
| M9-REQ-06 Errors and limits | yes | `api/problems.py`; every error test checks the body against the documented model (`fakes/api.py`); `test_a_rejected_value_is_not_echoed_back`, `test_an_unexpected_error_is_a_500_without_detail_and_is_logged`, `test_an_undeclared_body_over_the_limit_is_refused_as_it_arrives`, `test_a_declared_body_over_the_limit_is_refused_before_reading`, `test_api_responses_carry_the_security_headers_and_no_cors` |
| M9-REQ-07 The contract and running it | yes | `docs/openapi.json`, `docs/api.md`; `test_the_committed_contract_is_the_one_served`, `test_the_command_writes_the_committed_contract`, `test_errors_are_documented_as_the_problems_sent`, `test_no_documentation_page_is_served`, `test_health_is_503_when_the_database_does_not_answer` |

Suite: 927 passed (832 before M9), none skipped, with warnings treated as
errors, with plain `pytest` as CI runs it, and again in a fresh clone from
GitHub with dependencies installed from `requirements-dev.txt`.
`ruff check` and `ruff format --check` pass.

Deliberately breaking the code confirmed that the key tests can fail. Each
of these mutations failed at least one test: letting a request with no key
through, accepting a repeated ID with other content, answering a repeat
with 201, not counting a chunked body, ignoring a declared length, paging
the audit log without fetching one entry ahead, adding a decision route,
labelling problems as plain JSON in the contract, leaving outside detail
keys unnamed, and echoing a rejected value back.

An end-to-end run on a scratch database used the real commands and a real
server: `init`, `demo`, `web`, then curl for the health check, a missing
key (401 with the challenge), the counts, the queue, filing a request (201
with its location, stored in UTC), filing it again (200), filing it with
other content (409), a reviewer filing one (403), a reviewer posting a
decision (404), the audit log for an auditor and for the agent (403), the
headers, the contract, and a 300 KB body (413). `agent --once` then
planned the request filed over HTTP, and its two proposals joined the
queue. The examples in `docs/api.md` come from that run.

## Where the plan changed, and why

- **The key is checked in a dependency, before any input is validated.**
  The design opened the connection and checked the key inside each
  endpoint. FastAPI validates the query and body first, so a caller with
  no key and a bad body got a 422 describing the endpoint. The check now
  runs as a dependency with its own short connection, and the endpoint
  opens another for its work; the operation re-reads the principal by ID,
  so one deactivated between the two still fails.
- **The contract documents the real error shapes.** FastAPI adds its own
  422 shape to every route, which this API never sends. Each route now
  declares its refusals as problem models, the generated document labels
  them `application/problem+json`, and the tests check every real error
  body against those models.
- **`openapi` writes the file itself (`--out`).** On Windows, a PowerShell
  5.1 redirect saves the document as UTF-16.
- **The audit filter's kinds of record and the outside-detail keys moved
  to the data layer,** so the dashboard and the API refuse and mark the
  same things.
- **An audit page fetches one entry more than asked,** so `next` is null
  exactly on the last page instead of leading to an empty one.
- **Monitoring came with the frame (T02),** as the first endpoint the key
  tests could call.

## What was learned

- Under `from __future__ import annotations`, FastAPI resolves a
  parameter's annotation by name from the module's globals. A dependency
  alias defined inside the factory function was not found, and FastAPI
  quietly treated the parameter as a required query string. Dependencies
  that annotations name must live at module level.
- Starlette's error middleware re-raises after sending the 500 response,
  so the server logs an unexpected error as well as the API's own log
  line.
- Python 3.13 renamed some status phrases ("Unprocessable Content",
  "Content Too Large"), so tests check a problem's status, never its
  title.

## Known gaps carried forward

- **An intake system needs the agent's role.** Only the agent holds
  `request.ingest`, so a portal filing requests holds a key that can also
  propose and execute through the agent's other surfaces. An intake-only
  role needs a migration that rebuilds the principals table's role check.
- **No HTTPS;** the API, like the dashboard, listens on 127.0.0.1 only.
- **No rate limiting,** and lists other than the audit log take a limit
  but no cursor.
- An unexpected error's traceback is printed by the server as well as
  logged by the API. The server's copy goes through uvicorn's own logging
  configuration, which does not carry the credential redaction in
  `logs.py`. The same holds for the dashboard.
- Nothing stops a reviewer scripting the dashboard's forms with their own
  key; the audit trail names them for every decision (ADR-0016).
- Unchanged: the live connectors have not met a live system, the Claude
  extractor is tested with a stubbed client only, no live model has
  driven the MCP server, and no browser runs in CI.
