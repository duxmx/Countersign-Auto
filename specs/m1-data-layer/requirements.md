# M1: Data layer - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R4, JD-Q3, JD-R1
- **Related ADRs:** ADR-0002, ADR-0003, ADR-0004, ADR-0001 (backed by a
  database constraint here; fully enforced in M2 and M6)

## Problem

Every later milestone records something: an ingested email, a proposed
action, a reviewer's decision, an audit entry. Several reviewers can work the
approval queue at once, and mailbox polling delivers the same message more
than once. Without a data layer that handles both, the system creates
duplicate requests, lets two reviewers approve the same action, and keeps an
audit trail nobody can trust.

The posting asks for exactly this: implement and index the database used for
tracking concurrent requests (JD-R4), with SQL and relational design (JD-Q3),
validated by tests (JD-R1).

## Requirements

### M1-REQ-01: Schema created and versioned by code

WHEN the system opens a database THE SYSTEM SHALL bring it to the current
schema version, applying any missing numbered migrations in order.

- **M1-REQ-01a** Opening an empty database creates every M1 table and index.
- **M1-REQ-01b** Opening an up-to-date database again changes nothing.
- **M1-REQ-01c** The schema version is recorded in the database, and opening a
  database whose version is newer than the code knows is refused.
- **M1-REQ-01d** Every connection enforces foreign keys and uses write-ahead
  logging, so readers do not block the writer.

### M1-REQ-02: Idempotent ingestion (ADR-0002)

WHEN an email whose source message ID is already stored is ingested again
THE SYSTEM SHALL store nothing new and return the existing request.

- **M1-REQ-02a** `source_message_id` is UNIQUE in the database, so the rule
  holds even for code that skips the ingestion function.
- **M1-REQ-02b** A duplicate ingest reports that it was a duplicate, creates no
  second request and writes no second audit entry.

### M1-REQ-03: Every write to a mutable row is version-checked (ADR-0003)

WHEN a caller updates a request or a proposed action THE SYSTEM SHALL apply the
change only if the row still has the version the caller read, and otherwise
raise a conflict error and change nothing.

- **M1-REQ-03a** Every update function rejects a stale version with a conflict
  error, and each has a test proving it.
- **M1-REQ-03b** Two reviewers deciding the same action at the same time:
  exactly one succeeds, the other gets a conflict, and one decision is audited.
- **M1-REQ-03c** A successful update increments the version by exactly one.
- **M1-REQ-03d** A test scans the source for every SQL `UPDATE` and fails if
  one lacks a version condition.
- **M1-REQ-03e** Updating a row that does not exist raises a not-found error,
  distinct from a conflict.

### M1-REQ-04: Append-only audit log, enforced by the database (ADR-0004)

WHEN anything changes state THE SYSTEM SHALL record who did what to which
record, and SHALL refuse any attempt to change or remove a recorded entry.

- **M1-REQ-04a** An `UPDATE` on the audit log fails at the database.
- **M1-REQ-04b** A `DELETE` on the audit log fails at the database.
- **M1-REQ-04c** Every state-changing function writes its audit entry in the
  same transaction as the change.
- **M1-REQ-04d** If the audit entry cannot be written, the state change is
  rolled back too.

### M1-REQ-05: Indexed approval queue (JD-R4)

WHEN a reviewer opens the approval queue THE SYSTEM SHALL list pending actions
oldest first, served by an index rather than a table scan and sort.

- **M1-REQ-05a** The queue lists only pending actions, oldest first.
- **M1-REQ-05b** `EXPLAIN QUERY PLAN` for the queue query uses the queue index
  and no temporary sort.

### M1-REQ-06: The database refuses self-approval (backs ADR-0001)

WHEN an action is decided by the same principal that proposed it THE SYSTEM
SHALL reject the write at the database.

- **M1-REQ-06a** A CHECK constraint rejects a decision whose decider equals the
  proposer, even when written with raw SQL.
- **M1-REQ-06b** A CHECK constraint keeps status and decision consistent: a
  pending action has no decider, a decided one has a decider and a time.

## Out of scope

- Tables for API keys (M2), extracted facts and risk tiers (M3, M4),
  questionnaires (M4) and tickets (M5). Each arrives as a migration in its own
  milestone, so no column is designed before the work that needs it.
- Roles and permissions (M2). M1 stores principals as plain identifiers.
- PostgreSQL (later). The SQL stays portable where it costs nothing.
- Logging and retries (M5).

## Invariants touched

- **ADR-0002, ADR-0003, ADR-0004** are enforced here for the first time; see
  REQ-02 to REQ-04.
- **ADR-0001** gains a database-level backstop (REQ-06). The permission rules
  that make up the rest of it still land in M2 and M6.
- **ADR-0006** (zero credentials): the data layer is local SQLite and needs no
  credentials. Tests use temporary databases and never touch `data/`.
