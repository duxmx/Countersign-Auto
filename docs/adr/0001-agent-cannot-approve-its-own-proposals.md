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

- M1, the floor under rules 1 and 2: the `no_self_approval` CHECK constraint
  on `proposed_actions` (`src/countersign/db/migrations/0001_initial.sql`)
  rejects a decision by the proposer even for raw SQL, and an action that is
  not approved cannot be claimed for execution (`mark_executed` in M1,
  `claim_action` since M6). Tests:
  `test_proposer_cannot_decide_its_own_action`,
  `test_database_rejects_self_approval`,
  `test_unapproved_action_cannot_be_executed`.
- M2, rule 1: `ROLE_PERMISSIONS` in `src/countersign/auth/permissions.py`
  is the only place a grant exists, and no role holds both `action.propose`
  and `action.decide`. Test: `test_no_role_can_both_propose_and_decide`,
  over every role. Every operation in `src/countersign/operations.py` is
  guarded; `test_operation_matrix` calls each one as each role.
- M2, rule 2 above the floor: with a deliberately broken table granting the
  agent both permissions,
  `test_proposer_cannot_approve_own_proposal_even_with_both_permissions` and
  `test_second_key_does_not_change_identity` still refuse self-approval.
- M6, rule 3: the agent's executor reaches a connector only through
  `operations.execute`, which claims the action first, and only an approved
  action can be claimed; the database trigger from ADR-0012 refuses any
  other route to executing. Tests: `test_nothing_reaches_a_connector_without_approval`,
  `test_nothing_is_sent_until_a_reviewer_approves`,
  `test_a_rejected_email_is_never_sent_while_its_ticket_is`,
  `test_the_database_refuses_transitions_outside_the_lifecycle`. The agent
  role holds no decide permission, end to end:
  `test_the_agent_holds_no_more_than_its_role`.

## Known gaps

An administrator cannot approve anything, but can create a reviewer
principal and use its key; that is audited, not prevented (see ADR-0010).
