# ADR-0011: Retry an external call only where a repeat is safe

- **Status:** Accepted
- **Date:** 2026-12-11
- **Traces to:** JD-R2, JD-R5

## Context

Connectors to mail and ticketing systems fail in ordinary ways: timeouts,
throttling, a gateway error. The usual answer is to retry, and the usual
retry rule looks only at the error: retry every timeout and every 5xx.

That rule is safe for a read and unsafe for a write. A gateway timeout on
`sendMail` can arrive after the mail has gone. Retrying it sends the vendor a
second questionnaire; retrying a ticket creation opens a second ticket for
one approved action. In a system whose point is that a person countersigns
every action, an action that happens twice was only countersigned once.

## Decision

Whether a failed call is retried depends on the call as well as the failure.

- A call that only reads is retried on any transient failure.
- A call that changes something is retried only when the request certainly
  was not acted on: the connection never opened, or the service answered
  429 or 503. Any other failure raises `OutcomeUnknown` and is not repeated
  blindly.
- Where the other system can be searched for a key we send, the connector
  sends one, and after an unknown outcome looks it up before trying again.
  Where it cannot, the unknown outcome goes back to a person.
- Every live HTTP call goes through one function that applies these rules.

## Consequences

Some failures that a blind retry would have fixed now need a person to look.
That is the intended trade: a duplicate email to a vendor cannot be recalled.
Each connector must declare whether each call changes something. The helper
has no default for it, so a new call that forgets fails on its first run
instead of quietly getting the read rule.

## Enforced by

- M5: `HttpService.call` (`src/countersign/connectors/http.py`) applies the
  rule, with `changes_state` a required argument. Tests:
  `test_a_change_is_not_repeated_after_an_ambiguous_failure` and
  `test_a_change_is_retried_when_it_certainly_was_not_acted_on` (both
  parametrised over every failure kind),
  `test_every_call_must_say_whether_it_changes_state`.
- M5: ServiceNow tickets carry the action's key in `correlation_id` and are
  looked up after an unknown outcome
  (`test_ticket_is_not_duplicated_after_an_unknown_outcome`,
  `test_a_lost_create_is_filed_again_once_it_is_known_to_be_missing`). Graph
  `sendMail` has no lookup, so it is never repeated after one
  (`test_send_is_not_repeated_after_an_ambiguous_failure`).
- M5: `test_only_the_http_module_can_send_a_request` fails if any other
  module imports an HTTP library, so no call can go around the rule.
- After M11: the ticket key carries a random id made once per database
  (migration 0007, `db.ticket_key`), as `countersign-<id>-action-<n>`, so
  two databases filing into one instance never find each other's tickets.
  Actions from before the migration keep `countersign-action-<n>`, the key
  they may already have filed under (`tests/test_db_installation.py`).

## Known gaps

- The ServiceNow lookup after an unknown outcome assumes a ticket the
  instance created is visible to the next read. That holds for a single
  instance database; it has not been tested against a live instance.
- A copy of a database file run alongside the original shares its id, so
  the two would find each other's tickets. A restored backup sharing it is
  the point: its retries must find what it filed.
- The Anthropic SDK retries its own calls and is not wrapped. Extraction
  changes nothing outside the system, so a repeat is safe there anyway.
