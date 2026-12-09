# ADR-0001: No principal can approve its own proposal

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-S3, JD-R5, JD-P4

## Context

The workflow requires a person to approve every proposed action. If the agent
can both propose and approve, approval is a formality. Role separation alone
is not enough: the previous prototype separated `analyst` from `approver`, but
gave `admin` both permissions, so an agent running with an admin key could
approve its own proposal.

## Decision

1. Proposing and approving are separate permissions, and no role is granted
   both.
2. Independently of roles, an approval is rejected when the approving
   principal is the principal that made the proposal.
3. Nothing reaches an external system except through an approved action.

Rule 2 is the real guarantee; rule 1 keeps the common case obvious. Both are
needed because a future role change could quietly break rule 1.

## Consequences

Operating the system takes at least two keys held by different principals.
Throughput is bounded by reviewers, which is the intended trade.

## Enforced by

- Planned in M2: a permission table with no role holding both permissions,
  and a test that asserts that over every role.
- Planned in M6: `test_proposer_cannot_approve_own_proposal_even_with_both_permissions`.

## Known gaps

None yet; nothing is built.
