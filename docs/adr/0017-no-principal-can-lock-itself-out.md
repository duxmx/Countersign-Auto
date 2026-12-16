# ADR-0017: No principal can take away its own access

- **Status:** Superseded in part by ADR-0022 (access can also lapse with time; recovery restores it)
- **Date:** 2026-12-14
- **Traces to:** JD-R5, JD-P4

## Context

M10 adds commands that deactivate principals and revoke keys. ADR-0010
listed the risk as a known gap: an administrator could deactivate itself,
or revoke the last working administrator key. Nobody could then manage
principals, and `init` refuses to run once a principal exists, so the
only way back would be a new database, losing the audit trail with it.

Two simpler rules were considered and rejected:

- **Keep at least one other administrator.** A lone administrator could
  then do nothing to itself, including rotating its own key, and most
  local installations have one administrator.
- **A database trigger counting administrators.** The database does not
  know who is acting, so it could not tell a handover between two
  administrators from a lockout, and would block legitimate changes.

## Decision

The operations layer refuses two changes, whoever makes them and on every
entry point:

1. A principal deactivating itself.
2. A principal revoking its own last unrevoked key.

Each check runs in the same transaction as the write it guards.

Together they keep at least one active administrator holding a working
key. An administrator's access ends only by deactivation or by losing its
last key. Every such change is made by an active administrator with a
working key, and the rules stop it from doing either to itself, so
whoever makes the last such change still has access.

## Consequences

Rotating your own key means issuing a new one first, then revoking the
old one. Removing an administrator needs another administrator. A key
leaked from a lone administrator is replaced the same way: issue, then
revoke the leaked one.

## Enforced by

- `revoke_key` and `deactivate_principal` in `src/countersign/operations.py`,
  raising `LockoutRefused` from `src/countersign/auth/principals.py`.
- Tests in `tests/test_key_management.py`:
  `test_an_administrator_cannot_deactivate_itself`,
  `test_an_administrator_cannot_revoke_its_last_key`,
  `test_an_administrator_can_rotate_its_own_key`,
  `test_no_sequence_leaves_no_working_administrator_key` (five attempted
  lockouts by two administrators, each acting only through its own key) and
  `test_a_refused_lockout_writes_nothing`.
- On the command line, `tests/test_cli_admin.py`:
  `test_deactivate_refuses_yourself_unknown_names_and_repeats`,
  `test_revoke_refuses_unknown_repeated_and_own_last`,
  `test_rotating_your_own_key_end_to_end`.
- M14: the rule counts working keys, neither revoked nor expired
  (ADR-0022): `test_an_expired_key_is_not_a_second_way_in`,
  `test_a_principal_can_revoke_its_own_expired_key` and
  `test_a_key_about_to_expire_still_counts_until_it_does`
  (`tests/test_key_expiry.py`).

## Known gaps

- The data-layer functions underneath do not check; like every other rule
  the operations layer holds, a raw call into `countersign.auth.principals`
  can break it.
- The rule keeps an administrator able to act. It does not stop an
  administrator from removing every other administrator.
