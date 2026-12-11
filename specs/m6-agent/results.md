# M6: Agent orchestration and the approval gate - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M6-REQ-01 Plan a request | yes | `agent/drafts.py`, `operations.plan`; `test_the_email_goes_to_the_requester_alone`, `test_vendor_and_requester_questions_are_separate_and_complete`, `test_ticket_priority_follows_the_tier`, `test_drafts_are_deterministic`, `test_planning_is_one_transaction` (a second connection plans the same request mid-transaction) |
| M6-REQ-02 What is approved is what is executed | yes | `agent/payloads.py`, migration 0005, `agent/executor.py`; `test_propose_stores_the_validated_form`, `test_what_was_proposed_cannot_change` and `test_who_decided_cannot_change` in raw SQL, `test_executor_sends_the_approved_payload_verbatim` |
| M6-REQ-03 The gate | yes | `test_nothing_reaches_a_connector_without_approval`, `test_nothing_is_sent_until_a_reviewer_approves`, `test_the_database_refuses_transitions_outside_the_lifecycle` |
| M6-REQ-04 At most once per approval | yes | `claim_action`, `finish_action`, `expire_claims`; `test_two_executors_one_send`, `test_each_connector_error_leads_to_its_status`, `test_a_released_ticket_is_not_filed_twice`, `test_our_own_bug_leaves_the_claim_for_recovery`, `test_a_stale_claim_becomes_unknown` |
| M6-REQ-05 A person settles an unknown outcome | yes | `operations.resolve`; `test_a_person_settles_an_unknown_outcome`, `test_a_reviewer_settles_an_unknown_send`, `test_the_audit_trail_tells_the_whole_story` |
| M6-REQ-06 Track status | yes, against the mock and the ServiceNow emulator | `agent/tracking.py`; `test_a_finished_ticket_closes_its_request`, `test_tracking_reads_servicenow_state`, `test_only_the_agent_tracks` |
| M6-REQ-07 One run of the agent | yes | `agent/runner.py`; `test_ingest_twice_creates_no_duplicates` over the twelve samples and a resend, `test_a_mailbox_outage_does_not_stop_the_rest_of_the_run`, `test_the_agent_holds_no_more_than_its_role` |
| M6-REQ-08 An entry point | yes | `src/countersign/__main__.py`; `tests/test_cli.py`, including a real `python -m countersign init` in a child process and `test_agent_logs_as_json_with_its_key_redacted` |

Suite: 600 passed (462 before M6), none skipped, run with warnings treated
as errors. `ruff check` and `ruff format --check` pass.

Deliberately breaking the code confirmed that the key tests can fail.
Narrowing the fixed-content trigger so it never fires failed every
content and decider case; recovering a stale claim as approved instead of
unknown failed the stale-claim tests; leaving the agent's key out of the
log redactor failed the CLI redaction test.

## Where the plan changed, and why

- **The version-guard test learned named parameters.** `finish_action`
  writes `version = :version`, and the M1 guard that checks every mutable
  UPDATE only recognised `?`. It was widened, with control cases showing
  it still catches an unguarded write.
- **Tracking skips a ticket filed in another system.** Not in the plan. A
  ticket number from the mock means nothing to ServiceNow, so after a
  change of configuration the agent would have asked about a ticket that
  does not exist, or a different one. Each action records which service
  filed it, and tracking reports a mismatch instead of reading it.
- **A key that authenticates but is not the agent's is refused plainly.**
  The permission table already stopped a reviewer's key from doing
  anything; the command line now says so instead of printing a traceback.
- **The agent's key is cleared in tests like a credential.** It switches on
  no external service, so it stays outside `CREDENTIAL_ENV_VARS`, but a key
  exported in a developer's shell should not change what a test sees.
  `SECRET_ENV_VARS` holds it.
- **`python -m countersign` needs `src` on the path.** The project runs
  from source and is not packaged (M0). Packaging it now would be a build
  change in the middle of an unrelated milestone, so the README gives the
  `PYTHONPATH` line instead, and a test runs the real module that way.

## What was learned

- A draft test hard-coded the HIGH tier for a sample that is CRITICAL,
  because health data with write access triggers a floor. The test now
  reads the tier from the assessment rather than restating the policy.
- The first version of the planning race test played the "other agent"
  inside our own transaction, which proves nothing about concurrency. It
  now uses a second connection.
- The first push of the pull request failed CI: the command-line tests
  imported a helper as `tests.test_agent_run`, which resolves only when the
  repository root is on the path. `python -m pytest`, used locally and in
  the fresh-clone check, puts it there; CI's plain `pytest` does not. The
  helper moved to `tests/fakes/inbox.py`, and the local checks now run plain
  `pytest` as CI does.

## Known gaps carried forward

- **Nothing to see in a local run without live connectors.** The mock
  mailbox starts empty and the mocks do not outlive the process, so a ticket
  filed by one run is reported as "no such ticket" by the next. The whole
  workflow is shown in `tests/test_agent_run.py`. The dashboard (M8) is the
  natural place for a demo inbox.
- **Approval is through the operations layer** until the dashboard (M8) or
  the REST API (M9).
- **Mail has no idempotency key at the provider.** An email whose send is
  unknown may or may not have gone; the person settling it has to check
  (ADR-0012).
- **Stale claims are found by clock** (15 minutes by default), assuming one
  clock. A late finish is not overwritten
  (`test_a_claim_finished_meanwhile_is_not_overwritten`).
- **Tracking reads every open ticket on every run.** Webhooks are later work.
- Unchanged from M5: neither live connector has met a live system, and the
  Claude extractor is tested with a stubbed client only.
