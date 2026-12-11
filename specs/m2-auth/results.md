# M2: Auth and permissions - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M2-REQ-01 Principals and keys, stored safely | yes | `auth/keys.py`, migration 0002; `test_raw_key_is_never_stored` (every table, the audit log and `repr`), `test_principal_can_hold_several_keys`, `test_principal_name_and_role_cannot_change` |
| M2-REQ-02 Authentication | yes | `authenticate`; `test_valid_key_resolves_to_its_principal` (every role), `test_every_bad_key_gets_the_same_error` (six cases), `test_hashes_are_compared_in_constant_time` |
| M2-REQ-03 One permission table | yes | `auth/permissions.py`; `test_no_role_can_both_propose_and_decide` (every role), `test_roles_match_the_database_check`, `test_table_cannot_be_changed_at_run_time` |
| M2-REQ-04 Every operation guarded | yes | `operations.py`; `test_every_operation_declares_a_permission`, `test_every_operation_has_a_matrix_case`, `test_operation_matrix` (10 operations by 4 roles, refusals write nothing), `test_no_operation_accepts_an_actor` |
| M2-REQ-05 Self-approval refused whatever the permissions | yes | `test_proposer_cannot_approve_own_proposal_even_with_both_permissions`, `test_second_key_does_not_change_identity` |
| M2-REQ-06 Key and principal lifecycle | yes | bootstrap, revoke and deactivate tests in `tests/test_auth_principals.py`, including version conflicts |

Suite: 148 passed, 1 skipped (the M0 credential test, still without cases;
M2 stores keys in the database, so it added no credential variable). A
fresh clone from GitHub passes `pytest`, `ruff check` and
`ruff format --check`. CI on the branch head: lint, test (Python 3.11) and test (Python 3.13) all green.

## Where the plan changed, and why

- **The guard reads the principal from the database.** The design had the
  decorator check the role on the `Principal` object passed in. That object
  is a plain dataclass, so code could build one claiming `admin`. The guard
  now re-reads role and active flag by id and checks the name matches, so a
  forged role is ignored and a principal deactivated after login is refused
  on its next call. Tests: `test_a_forged_role_is_ignored`,
  `test_a_forged_name_is_refused`,
  `test_a_principal_deactivated_after_login_is_refused`.
- **A matrix-coverage test was added.** `test_every_operation_has_a_matrix_case`
  makes a new operation fail CI until it is added to the role matrix, so the
  matrix cannot silently go stale.
- **Conflict messages for tables without a status.** M1's conflict helper
  assumed a `status` column; `api_keys` and `principals` have none. It now
  reads the whole row and words the message accordingly.
- **No operation changes a request's status yet.** M1's `set_request_status`
  is not exposed: which role closes a request is a workflow decision for M6.

## What was learned

- Breaking a rule on purpose is the clearest proof that another rule holds
  without it. The self-approval tests grant both permissions first, then
  show the refusal still happens.
- An authorization check is only as good as what it trusts. Checking the
  object a caller hands in is checking the caller's claim.
- Uniform failure is easy to state and easy to break: each new failure case
  needs its own row in the parametrized test.

## Known gaps carried forward

- An administrator can create a reviewer and use its key: audited, not
  prevented (ADR-0010).
- Data-layer functions below `operations.py` accept any actor string; every
  later entry point must go through the operations layer.
- Failed authentication is not recorded; operational logging is M5.
- An administrator can deactivate itself or the last administrator.
- `proposed_by` and `decided_by` are names, not foreign keys to `principals`.
- Each guarded call makes one extra query to re-read the principal; fine at
  this scale, worth caching per request if it ever is not.
