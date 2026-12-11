# ADR-0010: API keys are hashed and bound to principals

- **Status:** Accepted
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

- Planned in M2: `test_raw_key_is_never_stored`,
  `test_second_key_does_not_change_identity`,
  `test_principal_name_and_role_cannot_change`.

## Known gaps

None yet; nothing is built.
