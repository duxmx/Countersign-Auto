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

- Planned in M6: raw-SQL tests of both triggers,
  `test_executor_sends_the_approved_payload_verbatim`,
  `test_two_executors_one_send`, `test_a_stale_claim_becomes_unknown`.

## Known gaps
