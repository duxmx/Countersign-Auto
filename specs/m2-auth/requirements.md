# M2: Auth and permissions - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R5, JD-P4, JD-S3
- **Related ADRs:** ADR-0001 (rule 1 enforced here), ADR-0003, ADR-0004,
  ADR-0010 (written in this milestone)

## Problem

M1 records who did what, but "who" is any string a caller passes. Nothing
checks that the caller is who it says, or that it is allowed to act. The
posting asks for production readiness, naming authentication and permissions
first (JD-R5), in a compliance setting (JD-P4) where people approve every
action the agent proposes (JD-S3). ADR-0001 rule 1, that no role may both
propose and approve, also lands here.

## Requirements

### M2-REQ-01: Principals and keys, stored safely

WHEN an API key is issued THE SYSTEM SHALL show the raw key once, store only
its hash, and bind it to exactly one principal.

- **M2-REQ-01a** The raw key appears in no table, audit entry or exception.
- **M2-REQ-01b** A principal can hold several keys; identity, and so the
  self-approval rule, attaches to the principal, not the key.
- **M2-REQ-01c** Principal names are unique and never change, because M1
  records them as the actor in every audit entry.

### M2-REQ-02: Authentication

WHEN a request presents an API key THE SYSTEM SHALL resolve it to an active
principal, or refuse it.

- **M2-REQ-02a** A valid key for an active principal resolves to that
  principal and its role.
- **M2-REQ-02b** A malformed, unknown, revoked or deactivated key is refused
  with one error whose message does not say which case it was.
- **M2-REQ-02c** Hashes are compared in constant time.

### M2-REQ-03: One permission table (ADR-0001 rule 1)

WHEN code asks whether a role may do something THE SYSTEM SHALL answer from a
single table mapping roles to permissions.

- **M2-REQ-03a** Every role and permission is an enum member; the table is the
  only place a grant exists.
- **M2-REQ-03b** No role holds both the propose and the decide permission,
  checked over every role.
- **M2-REQ-03c** A principal with an unknown role is refused at the database.

### M2-REQ-04: Every operation is guarded

WHEN an authenticated principal invokes an operation THE SYSTEM SHALL check
the permission it requires before doing anything.

- **M2-REQ-04a** An operations layer is the authorized way in: each public
  operation declares exactly one required permission.
- **M2-REQ-04b** A test fails if any public operation declares none.
- **M2-REQ-04c** For every operation and every role, a role without the
  permission is refused and nothing is written.
- **M2-REQ-04d** Operations record the authenticated principal's name as the
  actor; callers cannot supply a different one.

### M2-REQ-05: Self-approval refused whatever the permissions (ADR-0001 rule 2)

WHEN a principal decides an action it proposed THE SYSTEM SHALL refuse it,
even if a misconfigured table granted that principal both permissions.

- **M2-REQ-05a** `test_proposer_cannot_approve_own_proposal_even_with_both_permissions`.
- **M2-REQ-05b** The same principal using a second key is still refused.

### M2-REQ-06: Key and principal lifecycle

WHEN keys and principals are managed THE SYSTEM SHALL allow it only to
administrators, version-check each change and audit it.

- **M2-REQ-06a** The first administrator can be created only while no
  principal exists (bootstrap); afterwards only an administrator creates
  principals.
- **M2-REQ-06b** Issuing and revoking keys and deactivating principals are
  version-checked (ADR-0003) and audited (ADR-0004), with the key prefix but
  never the key.
- **M2-REQ-06c** A revoked key and a deactivated principal stay in the
  database, so the audit trail still resolves.

## Out of scope

- Transport (HTTP headers, dashboard login): M8 and M9 call `authenticate`.
- Key expiry, rotation reminders, rate limiting, lockout after failures.
- Auditing failed authentication: the audit log needs an entity, and failed
  attempts belong in operational logging (M5).
- Changing a principal's role: deactivate and create a new principal, so an
  actor's role at the time of each audit entry never changes under it.
- A command-line tool for issuing keys: functions only, a CLI with M9.

## Invariants touched

- **ADR-0001:** rule 1 enforced (REQ-03b); rule 2 tested above the database
  floor (REQ-05). Rule 3, the gate before external systems, stays in M6.
- **ADR-0003:** new mutable tables carry `version`; the M1 scan test covers
  their UPDATEs automatically.
- **ADR-0004:** every management action is audited.
- **ADR-0006:** keys live in the database, not the environment, so no
  credential variable is added; tests create their own principals.
