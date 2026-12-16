# M14: Key expiry - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R5, JD-P4
- **Related ADRs:** ADR-0003, ADR-0004, ADR-0010, ADR-0015, ADR-0017,
  ADR-0022 (new)

## Problem

A key works until an administrator revokes it (`SECURITY.md` lists this as
a limit). A key copied into a script, a shell history or a colleague's
notes stays good for as long as nobody notices. Standard practice is that
a credential for software has a lifetime, so a forgotten copy stops
working by itself.

Expiry brings a hazard this project has already ruled on. ADR-0017 keeps
at least one administrator able to act, by refusing the two changes that
would take a principal's own access away. Time is a third way to lose
access, and no rule about who may do what can refuse it. If the only
administrator's key expires, nobody can issue a new one, and `init`
refuses to run once a principal exists. The plan has to close that door
before it opens it.

## Requirements

### M14-REQ-01: Every key has an expiry

- **M14-REQ-01a** A key is issued with an expiry: 90 days by default, or
  1 to 365 days when the administrator says so.
- **M14-REQ-01b** The database refuses a new key with no expiry.
- **M14-REQ-01c** A key's expiry is fixed for life: the database refuses
  any change to it. Renewing means issuing a new key.
- **M14-REQ-01d** Keys that exist when the migration runs get 90 days from
  that moment, so upgrading never ends a working key on the spot.

### M14-REQ-02: An expired key stops working

- **M14-REQ-02a** Authentication refuses an expired key with the same
  uniform error as any other bad key. The reason, `expired`, goes to the
  operator's log with the key's prefix, never to the caller (ADR-0010).
- **M14-REQ-02b** This holds on every entry point: the REST API, the MCP
  server, the command line and the dashboard's key sign-in.
- **M14-REQ-02c** A dashboard session opened with a key ends when that key
  expires, as it does when the key is revoked (ADR-0015).

### M14-REQ-03: Expiry is visible

- **M14-REQ-03a** Issuing a key prints when it expires.
- **M14-REQ-03b** `principals list` shows each key's expiry, marks an
  expired key as expired, and marks one within 14 days of expiring.
- **M14-REQ-03c** The audit entry for an issued key records its expiry.

### M14-REQ-04: The lockout rule counts working keys

- **M14-REQ-04a** A principal cannot revoke its own last working key,
  where working now means not revoked and not expired. An expired key
  beside it does not count as a second one.
- **M14-REQ-04b** A principal can revoke its own expired key.

### M14-REQ-05: Expiry cannot lock an installation out for good (ADR-0022)

- **M14-REQ-05a** `keys recover <name>` issues a key to an active
  administrator without a key to act under, and only while no active
  administrator holds a working key.
- **M14-REQ-05b** While any active administrator holds a working key it is
  refused and writes nothing, as it is for a name that is not an active
  administrator.
- **M14-REQ-05c** The check and the issue are one transaction.
- **M14-REQ-05d** The audit log records the recovery under an actor name
  no principal can have, so it cannot pass for an administrator's act.

### M14-REQ-06: Documentation

- **M14-REQ-06a** ADR-0022, `docs/deployment.md`, `SECURITY.md`, the
  README, `CONTRIBUTING.md` and `docs/traceability.md` are updated, and
  ADR-0010, ADR-0015 and ADR-0017 gain their evidence.

## Out of scope

- Warning anyone by email or on the dashboard before a key expires. The
  list shows it; nothing pushes it.
- Rotating keys automatically.
- A lifetime per role, or one set in configuration.
- Expiring a person's link to their Microsoft account. Their sessions
  already last at most eight hours.

## Invariants touched

- **ADR-0003:** issuing is an insert and revoking stays version-checked;
  the expiry column is never updated at all.
- **ADR-0004:** recovery is the second write with no principal behind it,
  after bootstrap. It is audited like every other write.
- **ADR-0006:** nothing here needs a credential to run or to test. Tests
  pass the time in; none waits.
- **ADR-0007:** no key can be without an expiry: the schema refuses one,
  so there is no unknown lifetime to read as everlasting.
