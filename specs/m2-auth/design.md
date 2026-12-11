# M2: Auth and permissions - Design

- **Status:** Shipped (frozen)
- **Implements:** M2-REQ-01 to M2-REQ-06

## Approach

**Layout.**

```
src/countersign/auth/
  __init__.py
  permissions.py   Role, Permission, ROLE_PERMISSIONS, can(), require()
  keys.py          generate_key(), hash_key(), parse_key()
  principals.py    bootstrap_admin(), create_principal(), issue_key(),
                   revoke_key(), deactivate_principal(), authenticate()
src/countersign/db/migrations/
  0002_principals.sql
src/countersign/operations.py   the guarded entry points
```

**Schema (migration 0002).**

| Table | Columns | Notes |
|---|---|---|
| `principals` | `id`, `name` UNIQUE, `role` CHECK in the role list, `active`, `version`, `created_at`, `updated_at` | a person or an agent |
| `api_keys` | `id`, `principal_id` FK, `prefix` UNIQUE, `key_hash`, `revoked_at`, `version`, `created_at`, `updated_at` | one principal, many keys |

A trigger rejects any UPDATE of `principals.name` or `principals.role`
(REQ-01c and the "no role changes" rule), so neither can be rewritten even by
raw SQL. Revoked keys and inactive principals are never deleted (REQ-06c).

**Key format.** `cs_<prefix>_<secret>`: an 8-character random prefix, stored
in clear and indexed for lookup, and a 32-byte random secret from `secrets`.
The stored hash is SHA-256 of the whole key. A slow password hash (bcrypt,
argon2) is not needed: those defend low-entropy human passwords against
guessing, and a 256-bit random secret cannot be guessed. The prefix also
lets an administrator name a key in the audit log without exposing it.

**Authentication.** Parse the key; look up by prefix; compare hashes with
`hmac.compare_digest`; check the key is not revoked and the principal is
active. Every failure raises the same `AuthenticationError("invalid API key")`
so a caller cannot probe which keys exist (REQ-02b).

**Roles and permissions.**

| Role | Permissions |
|---|---|
| `agent` | `request.ingest`, `action.propose`, `action.execute`, `queue.view` |
| `reviewer` | `action.decide`, `queue.view`, `audit.view` |
| `auditor` | `queue.view`, `audit.view` |
| `admin` | `principal.manage`, `queue.view`, `audit.view` |

`admin` deliberately holds neither `action.propose` nor `action.decide`: in
the previous prototype it held both. `action.execute` belongs to the agent
because execution only ever follows an approval, which M1 already enforces in
the database.

**Operations.** `operations.py` holds one function per use case, each
decorated `@requires(Permission.X)`. The decorator checks the principal's
role against the table before the body runs, records the permission on the
function, and the body passes `principal.name` as the actor to the M1 data
layer. A test walks the module's public functions and fails on any without a
recorded permission (REQ-04b). A matrix test calls every operation as every
role and expects refusal exactly where the table says so, with no rows
written (REQ-04c).

## Decisions

- **Identity is the principal, not the key** (ADR-0010). If the self-approval
  rule compared keys, a principal with two keys could approve its own work.
- **SHA-256, not a password hash**, for the reason above. Recorded in ADR-0010
  so a reviewer sees it was chosen, not missed.
- **Roles are fixed per principal.** Changing a role would make past audit
  entries ambiguous about what the actor was allowed to do at the time.
- **Bootstrap only on an empty table.** The first administrator has no one to
  authorize it; allowing bootstrap only when no principal exists means it can
  never be used to mint a second administrator later.
- **Principal columns in M1 tables stay text.** `proposed_by` and `decided_by`
  hold the principal name, which is unique and immutable. Making them foreign
  keys needs a table rebuild in SQLite for little gain while the operations
  layer is the only writer; recorded as a known gap.

## Alternatives considered

| Option | Why not |
|---|---|
| bcrypt or argon2 for key hashes | Built for guessable passwords; adds a dependency and per-request cost for no gain on random keys |
| Store keys encrypted | Encryption is reversible, so a database leak plus the encryption key leaks every API key; a hash cannot be reversed |
| OAuth or JWT | Needs an identity provider; out of scope for a local system, and harder to run with zero credentials |
| Permission checks inside each data-layer function | Mixes "is this allowed" with "how is it stored"; M1 functions stay usable by tests and migrations, and the guard lives in one layer |
| Roles in a database table | Grants could then change at run time without a code review; a code table is reviewed in a pull request |

## Risks and open questions

- **An administrator can mint a reviewer.** `admin` cannot approve anything
  itself, but it can create a reviewer principal and use that key. This is a
  collusion risk every system with an administrator has. It is not prevented;
  it is made visible, because every principal creation and key issue is
  audited with the administrator's name. Recorded as a known gap.
- **The data layer still accepts any actor string.** Code that bypasses
  `operations.py` can write any name. Acceptable while the operations layer
  is the only production caller; M6, M7 and M9 must go through it.

## Verification

| Requirement | How it is shown |
|---|---|
| M2-REQ-01 | `test_raw_key_is_never_stored`, `test_principal_can_hold_several_keys`, `test_principal_name_and_role_cannot_change` |
| M2-REQ-02 | `test_valid_key_resolves_to_its_principal`, `test_every_bad_key_gets_the_same_error` (parametrized: malformed, unknown, wrong secret, revoked, deactivated) |
| M2-REQ-03 | `test_no_role_can_both_propose_and_decide`, `test_unknown_role_is_refused_by_the_database` |
| M2-REQ-04 | `test_every_operation_declares_a_permission`, `test_operation_matrix` (every operation by every role), `test_operations_record_the_principal_as_actor` |
| M2-REQ-05 | `test_proposer_cannot_approve_own_proposal_even_with_both_permissions`, `test_second_key_does_not_change_identity` |
| M2-REQ-06 | bootstrap tests, version-conflict tests for each management update, audit tests that find the prefix and not the key |
