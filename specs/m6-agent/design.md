# M6: Agent orchestration and the approval gate - Design

- **Status:** Shipped (frozen)
- **Implements:** M6-REQ-01 to M6-REQ-08

## Approach

**Layout.**

```
src/countersign/
  agent/
    __init__.py
    payloads.py      ActionKind, SendEmailPayload, CreateTicketPayload, parse_payload()
    drafts.py        draft_email(), draft_ticket() from an assessment
    executor.py      execute_action(): claim, call the connector, record
    runner.py        Agent.run_once() and RunReport
  __main__.py        python -m countersign init | agent
  db/migrations/0005_execution.sql
  db/actions.py      claim, finish, resolve, expire (replaces mark_executed)
```

**Action lifecycle.** Migration 0005 rebuilds `proposed_actions` (SQLite
cannot change a CHECK constraint in place) with three more statuses, result
columns and two triggers:

```
pending --decide--> approved --claim--> executing --> executed
   |                   ^                    |  |  \--> failed
   +--decide--> rejected                    |  +-----> unknown --resolve--> executed
                       +----release---------+                  \-resolve--> approved
```

- `proposed_actions_transitions`: a BEFORE UPDATE trigger that aborts any
  status change not in the diagram, so even raw SQL cannot execute an
  unapproved action or reopen a rejected one.
- `proposed_actions_content_is_fixed`: aborts any change to `request_id`,
  `kind`, `payload` or `proposed_by`; and to `decided_by` once set.
- New columns: `claimed_by`, `claimed_at`, `executed_at`, `result` (JSON,
  default `{}`), `outcome_detail`.
- New index `ix_requests_status (status, id)` for the agent's "received"
  scan.

Data-layer functions, each version-checked (ADR-0003) and audited:
`claim_action` (approved to executing), `finish_action` (executing to
executed, failed, unknown, or back to approved), `resolve_action` (unknown
to executed or approved), `expire_claims` (executing older than a cut-off
to unknown). `mark_executed`, which went from approved straight to
executed, is removed: it would let execution be recorded without a claim.
Its M1 tests are rewritten to the claim-and-finish path, with the same
behaviour checked.

**Payloads.** `ActionKind` is `send_email` or `create_ticket`.
`SendEmailPayload` (to, subject, body) and `CreateTicketPayload` (summary,
description, priority) are frozen pydantic models. `operations.propose`
validates the payload for its kind; the executor validates again and
records `failed` if the stored payload no longer parses.

**Drafts.** `draft_email(request, record)` and `draft_ticket(request,
record)` are plain functions over the stored request and the
`AssessmentRecord`. The email has the vendor, the tier, the reasons
(signals with points), the vendor's questions, then the requester's
clarifying questions. The ticket's priority is HIGH for CRITICAL and HIGH,
MEDIUM for MEDIUM, LOW for LOW.

**Planning.** `operations.plan(conn, principal, request_id)` requires
`action.propose`. In one transaction it reads the latest assessment,
proposes both actions and moves the request from `received` to `in_review`
at the version it read. A second planner gets `ConflictError` and its
proposals roll back with it.

**Execution.** `operations.execute(conn, principal, action_id, *,
expected_version, connectors)` requires `action.execute`:

1. claim at `expected_version` (one winner);
2. parse the payload; on failure, `failed`;
3. call the connector, outside any transaction;
4. record by outcome: success `executed` with result; `ConnectorRejected`
   `failed`; `ConnectorUnavailable` released to `approved`;
   `OutcomeUnknown` `unknown`.

A ticket's idempotency key is `countersign-action-{id}`, so a release and a
retry find the first ticket instead of opening a second (ADR-0011).

`operations.resolve(conn, principal, action_id, *, expected_version,
happened, note)` requires `action.decide`. `operations.recover_stale(conn,
principal, *, older_than)` requires `action.execute`.

**Tracking.** A new permission, `request.track`, held by the agent.
`operations.track(conn, principal, *, tickets)` reads each executed ticket
on an open request and closes the request when the ticket is resolved,
closed or cancelled. A ticket still open writes nothing.

**Reads for the agent.** `operations.view_requests(status)` and
`operations.view_actions(status)`, both `queue.view`, so the agent reads
through the guarded layer like any other entry point.

**Runner.** `Agent(conn, principal, connectors, extractor, *, stale_after)`
and `run_once() -> RunReport`. Steps in order: poll, plan each received
request (extract, assess, plan), execute each approved action, expire stale
claims, track. Each item catches only `ConnectorError` and `DataError`
(conflicts, missing rows) and records it in the report; anything else is a
bug and propagates.

**Entry point.** `python -m countersign init` migrates, bootstraps the
administrator and prints its key once. `python -m countersign agent [--once
| --interval N]` reads `COUNTERSIGN_AGENT_API_KEY`, authenticates, builds the
connectors and extractor from the settings, calls `configure_logging` with
`settings.secret_values()`, and runs. Creating the agent and reviewer
principals is an administrator operation; `init --with-demo-principals`
creates one of each and prints their keys.

## Decisions

- **Deterministic orchestration.** Every action is built from policy output
  and shown whole to the reviewer. A model never decides what is sent; M7
  gives a model the same guarded operations, so it inherits the gate.
- **A claim before the call.** The only way to act at most once on an
  approval when the process can die between calling out and writing down.
- **A stale claim becomes `unknown`, not `approved`.** Re-running it could
  repeat a change that happened (ADR-0011).
- **Content fixed by the database.** Code has no update path for a payload
  today, but the guarantee should not depend on nobody adding one.
- **The email goes to the requester, not the vendor.** The request names a
  vendor, not a vendor contact, and inventing an address is what ADR-0008
  forbids for names. The requester forwards the vendor section.
- **Templates, not a model, for the email text.** No paid calls, and the
  reviewer reads exactly what goes out either way.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep `mark_executed` (approved to executed) | Records execution without a claim; a crash mid-call would leave no trace |
| Treat a stale claim as approved | May send twice |
| Let the reviewer edit a proposal | Edits after review are what the content trigger forbids; reject and re-propose is auditable |
| One combined action per request | A reviewer may approve the ticket and reject a badly drafted email |
| An LLM agent loop choosing tools | No paid calls; and the gate must hold whatever chooses the actions, which M7 shows |
| A job queue (Celery, RQ) | One process and SQLite suffice locally; deployment beyond local is out of scope |

## Risks and open questions

- **Table rebuild.** Migration 0005 copies `proposed_actions`. Tested by
  migrating a database holding actions in every old status.
- **Clock-based stale claims** assume one clock; the cut-off is generous
  (default 15 minutes) and only moves actions to `unknown`, the safe side.
- **Tracking reads every open ticket each run.** Fine for a local queue;
  a large one would want webhooks (later).

## Verification

| Requirement | How it is shown |
|---|---|
| M6-REQ-01 | draft tests per section and priority; `test_planning_is_one_transaction` |
| M6-REQ-02 | payload validation tests; raw-SQL trigger tests; `test_executor_sends_the_approved_payload_verbatim` |
| M6-REQ-03 | `test_nothing_reaches_a_connector_without_approval`; raw-SQL transition tests |
| M6-REQ-04 | `test_two_executors_one_send`; one test per outcome; `test_a_stale_claim_becomes_unknown` |
| M6-REQ-05 | resolve tests; audit trail test over a full lifecycle |
| M6-REQ-06 | tracking tests with the mock and the ServiceNow emulator |
| M6-REQ-07 | runner tests; `test_ingest_twice_creates_no_duplicates` over the sample set |
| M6-REQ-08 | CLI tests via `main(argv)` with a temporary database |
