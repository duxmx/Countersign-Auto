# ADR-0012: What is approved is exactly what is executed, at most once

- **Status:** Accepted
- **Date:** 2026-12-11
- **Traces to:** JD-S3, JD-P4, JD-R5

## Context

ADR-0001 says nothing reaches another system until a person approves it.
That approval means something only if two further things hold.

First, the content must not change after the person read it. If a payload
could be edited, or regenerated at execution time from newer data, the
countersignature would cover a different email from the one sent.

Second, one approval must act at most once. An executor can run twice, or
die after calling out and before writing down what it did. Without a record
taken before the call, either case can send a vendor a second email from a
single approval.

## Decision

- An action's kind, payload, request and proposer are fixed once it exists,
  and its decider once set, enforced by a database trigger.
- An action is never deleted, so a rejected or failed proposal stays as
  evidence beside its audit entries.
- The executor sends the stored payload as it is, after validating it
  against the schema for its kind. Nothing is regenerated.
- Status changes follow one diagram, enforced by a database trigger:
  pending to approved or rejected; approved to executing; executing to
  executed, failed, unknown, or back to approved when the call certainly did
  not happen; unknown to executed or approved, by a person.
- Before any external call the executor claims the action with a
  version-checked write. Only one claim can win.
- A claim left in executing past a cut-off becomes unknown, never approved:
  the call may have happened, and only a person can say.

## Consequences

A reviewer who wants a different email rejects the proposal, and a new one
is proposed; there is no edit. A crash mid-call costs a person a look at the
unknown action. The table rebuild in migration 0005 is the price of moving
the status rules into the database.

## Enforced by

- M6: migration `0005_execution.sql` adds three triggers on
  `proposed_actions`. Raw-SQL tests in `tests/test_db_execution.py`:
  `test_the_database_refuses_transitions_outside_the_lifecycle`,
  `test_what_was_proposed_cannot_change`, `test_who_decided_cannot_change`,
  `test_an_action_is_never_deleted`, `test_an_executing_action_names_its_claimant`.
- M6, content: `operations.propose` stores the validated form of a payload
  and the executor sends it unchanged (`src/countersign/agent/executor.py`).
  Tests: `test_propose_stores_the_validated_form`,
  `test_executor_sends_the_approved_payload_verbatim`,
  `test_a_payload_that_no_longer_fits_fails_without_calling_out`.
- M6, at most once: the claim before the call
  (`test_two_executors_one_send`, `test_a_released_ticket_is_not_filed_twice`,
  `test_each_approved_action_is_sent_once`); an ambiguous failure or a stale
  claim becomes unknown, and only a person settles it
  (`test_each_connector_error_leads_to_its_status`,
  `test_our_own_bug_leaves_the_claim_for_recovery`,
  `test_a_stale_claim_becomes_unknown`, `test_a_person_settles_an_unknown_outcome`).

## Known gaps

- Mail has no idempotency key at the provider. An email whose send is
  unknown may or may not have gone; the reviewer has to check the sent
  folder before settling it. Tickets carry their action ID as a correlation
  ID, so ServiceNow can be asked.
- The triggers bind anything that goes through SQLite, not someone who can
  replace the database file. That is the same boundary as ADR-0004.
- Until the dashboard (M8), a person settles an unknown action through
  `operations.resolve`, not through a screen.
