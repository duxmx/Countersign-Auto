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

- Planned in M5: `test_send_is_not_repeated_after_an_ambiguous_failure`,
  `test_ticket_is_not_duplicated_after_an_unknown_outcome`, and a test that
  fails if any module other than the HTTP helper sends a request.

## Known gaps
