# M5: Email and ticketing connectors - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M5-REQ-01 One interface per kind of system | yes | `connectors/base.py`, `connectors/models.py`; `tests/test_connector_contract.py` runs one suite against the mocks and against both live connectors wired to emulators |
| M5-REQ-02 Mocks without credentials | yes | `connectors/registry.py`; `test_registry_uses_mocks_without_credentials`, `test_partial_configuration_is_refused_by_name_not_value`, `test_every_connector_variable_is_a_listed_credential` |
| M5-REQ-03 Retry only where a repeat is safe | yes | `retry.py`, `connectors/http.py`; `test_a_change_is_not_repeated_after_an_ambiguous_failure`, `test_ticket_is_not_duplicated_after_an_unknown_outcome`, `test_send_is_not_repeated_after_an_ambiguous_failure`, `test_only_the_http_module_can_send_a_request` with controls |
| M5-REQ-04 Errors that say what happened | yes | `connectors/errors.py`; one test per failure kind, malformed-body and wrong-shape tests, `test_a_wrong_password_is_rejected_at_once_without_echoing_it` |
| M5-REQ-05 Structured logging | yes | `logs.py`; redaction tests, `test_no_credential_reaches_the_log`, `test_failed_authentication_is_logged_without_the_key`, `test_a_fallback_is_logged_with_its_reason`, `test_only_the_logs_module_configures_handlers` |
| M5-REQ-06 Live connectors speak the documented APIs | yes, against emulators only | `connectors/servicenow.py`, `connectors/graph.py`, `tests/fakes/`; request-shape, token-cache and paging tests. **Never run against a live instance or tenant**; the README, `docs/connectors.md` and both docstrings say so |
| M5-REQ-07 Polling ingests each message once | yes | `operations.poll_inbox`; `test_polling_twice_ingests_each_message_once`, `test_polling_graph_end_to_end`, rejected-message test, the operation matrix |

Suite: 462 passed (287 before M5), none skipped, run with warnings treated
as errors. A fresh clone into a new Python 3.11 environment passes
`pytest`, `ruff check` and `ruff format --check`. CI on the branch head:
lint, test (Python 3.11) and test (Python 3.13) all green.

Deliberately breaking the code confirmed that the key tests can fail.
Removing the ServiceNow lookup after an unknown outcome, marking a create or
a send as a read, and removing the page-link host check each made the
intended test fail.

## Where the plan changed, and why

- **The HTTP client ignores the environment.** Not in the plan. The library
  reads proxy settings and `.netrc` credentials by default, which would let
  variables outside `CREDENTIAL_ENV_VARS` change a connector's behaviour
  (ADR-0006). `trust_env=False` turns that off, at the cost of proxy
  support.
- **Idempotency keys are restricted to safe characters.** A key is searched
  for in a ServiceNow encoded query, where `^` starts a new condition, so a
  free-form key could have rewritten the lookup.
- **Page links are followed only back to Graph.** The bearer token goes
  with each page request, so a link to another host is refused.
- **Plain-http ServiceNow URLs are refused,** since basic authentication
  over them would send the password in clear.
- **Rejected messages are logged by the poll, not the connector,** so the
  mock and every future mailbox get the same error line.
- **The single-send-point rule became "only `http.py` imports an HTTP
  library".** Scanning for request method calls would have caught every
  dictionary `.get`; scanning imports is exact. The registry names the
  transport type through a re-export so it needs no import of its own.
- **The ADR said a call that forgets `changes_state` "will not compile".**
  Python has no compile step; it fails on its first run instead. ADR-0011
  was corrected before merge.

## What was learned

- The plan's verification table promised `test_no_credential_reaches_the_log`
  across a failing live run. Writing it with logging at DEBUG and no
  secrets handed to the redactor tests the connectors themselves, not the
  safety net.
- One test's first failure was the test's own fault: a scripted failure
  meant for `sendMail` was used up by the token request, which is also a
  POST. Recorded here because the fix, fetching the token first, is
  easy to undo by tidying the test.
- Writing the configuration guide exposed a wrong figure in a docstring
  ("about fifteen seconds" of backoff; the defaults give at most 3.5). It
  is now pinned by a test, the same way the risk policy document is.

## Known gaps carried forward

- **Neither live connector has met a live system.** The emulators are
  written from the same documentation and would share a misreading. A free
  ServiceNow developer instance would allow a first manual check; Graph
  needs a Microsoft 365 tenant.
- No proxy support, as a consequence of ignoring the environment.
- A Graph token refused before its stated expiry (revoked, for example)
  is reported as a 401, not refreshed and retried.
- The poll starts from the newest stored `received_at`, shared by every way
  a request arrives (ADR-0002 known gaps). A rejected message is reported
  but not fetched again once a later message is stored.
- Nothing yet sends a questionnaire or opens a ticket as the result of an
  approved action; that is execution behind the approval gate, M6.
- `configure_logging` exists but no entry point calls it yet; the first one
  arrives with the agent in M6.
