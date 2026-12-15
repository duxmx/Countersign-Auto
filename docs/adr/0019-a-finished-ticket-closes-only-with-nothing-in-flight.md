# ADR-0019: A finished ticket closes its request only with nothing in flight

- **Status:** Accepted
- **Date:** 2026-12-14
- **Traces to:** JD-S3, JD-S2

## Context

A request closes when its review ticket is resolved, closed or cancelled
(M6-REQ-06a). ADR-0018 refuses to close a request by hand while any
proposal on it is still open, because the agent carries out every approved
action whatever its request's status (ADR-0012): an approved email on a
closed request would still be sent.

Closing by ticket did not apply the same rule. In the MCP run with live
ServiceNow behind it (`docs/mcp-live-run.md`), the Acme Labs ticket was
resolved while the questionnaire email was still pending, and tracking
closed the request anyway. On a copy of that database a reviewer could
then approve the email and the agent sent it, about a case the record
called closed. The model that ran tracking noticed and said so; nothing in
the code did.

## Decision

1. When tracking finds a request's ticket finished, it closes the request
   only if no proposal on it is pending, approved, being carried out or of
   unknown outcome: the same set ADR-0018 uses, from one definition.
2. Otherwise the request stays in review, and the tracking report names
   the open proposals for that ticket. It writes no audit entry, as a
   ticket still open writes none, so tracking every run does not fill the
   history with the same fact.
3. A later tracking run closes the request once every open proposal is
   decided or settled. The ticket is still read each run until then.
4. The check and the close are one transaction, so a proposal approved at
   the same moment cannot slip between them.

## Consequences

A resolved ticket no longer ends a case on its own; a person settles what
is left first, as ADR-0018 already asks of closing by hand. Every way a
request closes now has the same precondition, so a closed request has no
open proposal and, with ADR-0018 rule 6, never gets one.

A request can wait in review after its ticket is finished, and the
dashboard does not say why: the queue shows its open proposals, but not
that the ticket is done. The tracking report, the agent's log and the MCP
tool's result do.

## Enforced by

- `track_tickets` in `src/countersign/agent/tracking.py`;
  `OPEN_ACTION_STATUSES` in `src/countersign/db/actions.py`, shared with
  `close_request` in `src/countersign/operations.py`.
- Tests in `tests/test_agent_track.py`:
  `test_a_finished_ticket_waits_for_open_proposals` (each open status),
  `test_the_request_closes_once_the_open_proposals_are_settled`,
  `test_finished_proposals_do_not_hold_a_request_open`;
  over MCP, `test_tracking_names_what_holds_a_request_open` in
  `tests/test_mcp_server.py`.

## Known gaps

- A database that closed a request by ticket before this change may hold a
  closed request with a proposal still pending, and that proposal can
  still be approved and sent. Reject such proposals by hand; nothing finds
  them for you.
