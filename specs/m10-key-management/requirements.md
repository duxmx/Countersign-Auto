# M10: Principal and key management - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R5, JD-P4, JD-R6
- **Related ADRs:** ADR-0001, ADR-0004, ADR-0010, ADR-0017 (new)

## Problem

`init` creates the first principals and prints their keys. After that,
nothing on the command line or the dashboard can add a principal, issue a
key, revoke one or deactivate anyone. The operations exist and are tested
(`create_principal`, `issue_key`, `revoke_key`, `deactivate_principal`),
but no entry point calls them. So a leaked key cannot be revoked without
starting a new database, a new reviewer cannot be added, and keys cannot
be rotated. `docs/deployment.md` records this as a known gap. For
production readiness (JD-R5) it is the largest one.

Adding those commands opens a second problem that ADR-0010 lists as a
known gap: an administrator could deactivate itself, or revoke the last
working administrator key, and the system would then need a new database
to have an administrator again.

## Requirements

### M10-REQ-01: Administrator authentication

- **M10-REQ-01a** Every management command authenticates with the key in
  `COUNTERSIGN_ADMIN_API_KEY`, read from the environment, never from an
  argument, which would leave it in shell history and process lists.
- **M10-REQ-01b** No key, or a key that does not authenticate, exits 2
  with one message whatever the cause (ADR-0010). A key whose role lacks
  `principal.manage` exits 2 and says an administrator's key is needed.
- **M10-REQ-01c** The admin key is a secret like the other two Countersign
  keys: left out of `Settings`' repr, stripped from logs, and cleared by
  the test suite before every test.

### M10-REQ-02: Listing

- **M10-REQ-02a** `principals list` prints every principal with its role,
  whether it is active, and each of its keys by prefix with when it was
  issued and, if revoked, when.
- **M10-REQ-02b** The listing never contains a key hash or a raw key.

### M10-REQ-03: Adding and deactivating principals

- **M10-REQ-03a** `principals add NAME --role ROLE` creates the principal
  and issues its first key, printed once on stdout as `name (role): key`,
  the form `init` uses.
- **M10-REQ-03b** A principal name is 1 to 64 characters of letters,
  digits, `.`, `_` and `-`, starting with a letter or digit, so a name
  printed in the dashboard or the audit log cannot pass for another. The
  rule holds for every entry point, `init` included. A name already in
  use is refused.
- **M10-REQ-03c** `principals deactivate NAME` deactivates the principal.
  Its keys stop working on their next use; its history stays.

### M10-REQ-04: Keys

- **M10-REQ-04a** `keys issue NAME` issues another key for an active
  principal, printed once. Its existing keys keep working.
- **M10-REQ-04b** `keys revoke PREFIX` revokes the key with that prefix.
  The next request with it is refused, on every entry point.
- **M10-REQ-04c** Rotating a key is `keys issue` then `keys revoke` on the
  old prefix; the guide says so.
- **M10-REQ-04d** Every change is in the audit log under the acting
  administrator's name, as the existing operations already record it.

### M10-REQ-05: No lockout (ADR-0017)

- **M10-REQ-05a** No principal can deactivate itself.
- **M10-REQ-05b** No principal can revoke its own last unrevoked key.
- **M10-REQ-05c** Both are refused by the operations layer, on every entry
  point, inside the transaction that would make the change.
- **M10-REQ-05d** Together they keep at least one active administrator
  holding a working key: every change that removes an administrator's
  access is made by an active administrator with a working key, and it
  cannot remove its own. A test drives the obvious lockout sequences and
  shows an administrator key still works after each.

### M10-REQ-06: Errors

- **M10-REQ-06a** Exit 0 on success, 1 when the change is refused (an
  unknown name or prefix, a name in use, an invalid name, a deactivated
  principal, a lockout guard, a change made by someone else first), 2 for
  configuration or authentication problems.
- **M10-REQ-06b** Errors go to stderr, start with `error:` and carry no
  traceback.
- **M10-REQ-06c** Every command that opens the database reports a
  database newer than the code as an `error:` line and exit 2, not a
  traceback.

### M10-REQ-07: Documentation

- **M10-REQ-07a** `docs/deployment.md` replaces its known gap with the
  commands, including rotation and what to do about a leaked key.
- **M10-REQ-07b** ADR-0017 records the lockout rule; ADR-0010's known gaps
  point to it.
- **M10-REQ-07c** README, `docs/user-guide.md` and `docs/traceability.md`
  (JD-R5) are updated.

## Out of scope

- Management pages on the dashboard. A browser would then hold raw keys
  as they are issued, and the dashboard is read and decide only.
- Preventing an administrator from creating a reviewer and using its key.
  ADR-0010 accepts that as audited, not prevented.
- Renaming a principal or changing its role: both are fixed for life
  (ADR-0010). Create a new principal instead.
