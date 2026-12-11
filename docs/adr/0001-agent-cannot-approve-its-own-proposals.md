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
  rejects a decision by the proposer even for raw SQL, and `mark_executed`
  refuses any action that is not approved. Tests:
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
- Planned in M6, rule 3: the agent's executor carries out only approved
  actions, through `operations.execute`.

## Known gaps

Rule 3, the gate in front of external systems, is not built yet: there are
no connectors until M5 and no executor until M6. An administrator cannot
approve anything, but can create a reviewer principal and use its key; that
is audited, not prevented (see ADR-0010).
