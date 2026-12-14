# ADR-0018: A request closes by hand only with nothing in flight

- **Status:** Accepted
- **Date:** 2026-12-14
- **Traces to:** JD-S3, JD-P4

## Context

A request closes when its review ticket is finished in the ticketing
system (M6). A request whose ticket was rejected, or one that turns out to
be a duplicate or withdrawn, never closes, so M11 lets a person close one.

Two facts make that risky. The agent carries out every approved action
whatever its request's status (ADR-0012), so an approved email on a
request closed by hand would still go out. And until M11 nothing refused a
new proposal for a closed request, so a model's follow-up email could be
queued, approved and sent about a closed case.

## Decision

1. Closing by hand needs `request.close`, held by the reviewer role only.
   It is a judgement on the whole case, made on the dashboard; the REST
   API and the MCP server cannot do it (ADR-0013, ADR-0016).
2. Only a request in review can be closed by hand.
3. It is refused while any proposal on the request is pending, approved,
   being carried out or of unknown outcome. The refusal names each one.
   Rejected, executed and failed proposals are finished and do not block.
4. A reason is required, and the audit entry records it with who closed
   the request and that it was by hand.
5. The check and the close are one transaction, and the close is
   version-checked against the request the reviewer saw (ADR-0003).
6. No proposal can be made for a closed request, however it was closed.
   The data layer refuses it, so every entry point gets the rule.

## Consequences

Closing a request with open work takes several explicit steps: reject or
settle each open proposal on its own screen, then close. That is slower
than one button that does everything, and it means every decision is
recorded as a decision, not as a side effect of closing. A closed request
cannot be reopened; a new email files a new request.

## Enforced by

- `close_request` in `src/countersign/operations.py`, raising
  `CloseRefused`; the permission in `src/countersign/auth/permissions.py`.
- `propose_action` in `src/countersign/db/actions.py`, raising
  `RequestClosedError`.
- Tests in `tests/test_close_request.py`:
  `test_an_open_proposal_blocks_closing_and_is_named` (each open status),
  `test_a_request_with_only_finished_proposals_can_be_closed`,
  `test_only_a_request_in_review_can_be_closed`,
  `test_a_reason_is_required`, `test_the_close_is_version_checked`,
  `test_the_audit_entry_says_who_closed_it_by_hand_and_why`,
  `test_only_the_reviewer_role_may_close`; and
  `test_nothing_can_be_proposed_for_a_closed_request`,
  `test_a_follow_up_for_a_closed_request_is_refused` (over MCP).

## Known gaps

- There is no reopening. A request closed by mistake stays closed; the
  audit entry says who closed it and why.
