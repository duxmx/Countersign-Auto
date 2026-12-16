# ADR-0010: API keys are hashed and bound to principals

- **Status:** Superseded in part by ADR-0020 (how people sign in to the dashboard)
- **Date:** 2026-12-11
- **Traces to:** JD-R5, JD-P4

## Context

M2 adds authentication. Two choices shape everything above it: what an
identity is, and how a key is stored. If identity were the key, a principal
holding two keys would count as two people, and ADR-0001's "no principal
approves its own proposal" could be met on paper and broken in practice. If
keys were stored so they could be read back, a copy of the database would be
a copy of every credential.

## Decision

1. A **principal** (a person or an agent) is the identity. It has a unique,
   immutable name and one fixed role. It may hold several API keys; every
   rule about "who" compares principals, never keys.
2. A key is `cs_<prefix>_<secret>`, with a random 8-character prefix and a
   256-bit random secret. Only the prefix and the SHA-256 hash of the whole
   key are stored. The raw key is shown once, at issue.
3. SHA-256 is used rather than a password hash (bcrypt, argon2). Those slow
   down guessing of low-entropy passwords; a 256-bit random secret cannot be
   guessed, so a slow hash would add cost and a dependency for nothing.
4. Keys and principals are revoked or deactivated, never deleted, so every
   audit entry still names a principal that exists.

## Consequences

A lost key cannot be recovered, only revoked and reissued. Changing a role
means creating a new principal. An administrator can create principals,
including reviewers; that power is audited, not prevented.

## Enforced by

- M2: keys and hashing in `src/countersign/auth/keys.py`, principals and
  `authenticate` in `src/countersign/auth/principals.py`, tables and the
  identity trigger in `src/countersign/db/migrations/0002_principals.sql`.
  Tests: `test_raw_key_is_never_stored` (dumps every table and the audit
  log), `test_second_key_does_not_change_identity`,
  `test_principal_name_and_role_cannot_change` (raw SQL),
  `test_every_bad_key_gets_the_same_error`.
- M5: a refused key is logged with its reason and the key prefix only, never
  the key; a malformed key is not logged at all, since it may be a real
  secret pasted into the wrong field
  (`test_failed_authentication_is_logged_without_the_key`).
- M14: every key has an expiry fixed at issue, and an expired key gets the
  same uniform error with `expired` in the log (ADR-0022,
  `test_an_expired_key_fails_like_any_other_and_the_log_says_why`).
- M10: principals are added and deactivated, and keys issued and revoked,
  from the command line under an administrator's key
  (`src/countersign/__main__.py`, `tests/test_cli_admin.py`). Names are held
  to letters, digits, `.`, `_` and `-` on every entry point, `init`
  included, so a name cannot pass for another
  (`test_a_name_that_could_pass_for_another_is_refused`).

## Known gaps

- An administrator can create a reviewer and use its key. Every creation and
  key issue is audited with the administrator's name; nothing prevents it.
- The data-layer functions under `operations.py` still accept any actor
  string. Only the operations layer checks who the actor is, so every entry
  point added later (M6 to M9) must go through it.
- An administrator can deactivate itself, or the last administrator; the
  system would then need a fresh database to bootstrap again. Closed in
  M10 by ADR-0017: no principal can deactivate itself or revoke its own
  last working key.
