# ADR-0004: The audit log is append-only, enforced by the database

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-R3, JD-R5, JD-P4

## Context

A compliance reviewer must be able to trust that the audit trail shows what
happened. The previous prototype kept its audit log append-only by convention
only: nothing stopped an UPDATE or DELETE.

## Decision

The audit log accepts INSERT only. Database triggers reject UPDATE and DELETE
on the table, so the rule holds even for code that forgets it, and for anyone
with a database shell. Mistakes are corrected by writing a new entry.

## Consequences

Resetting a development database means dropping and recreating it, not
deleting rows. The table only grows; retention is out of scope.

## Enforced by

- M1: triggers `audit_log_no_update` and `audit_log_no_delete`
  (`src/countersign/db/migrations/0001_initial.sql`). Every state change
  writes its entry in the same transaction. Tests:
  `test_audit_update_is_rejected`, `test_audit_delete_is_rejected`,
  `test_failed_audit_write_rolls_back_the_change`,
  `test_failed_audit_write_rolls_back_the_decision`.

## Known gaps

The triggers stop mistakes and casual edits, not a determined administrator:
anyone with a database shell can drop a trigger first and then edit the
table. The Context's "anyone with a database shell" holds only for someone
who does not do that. Tamper evidence, such as chaining each entry to the
hash of the one before, would make such an edit detectable; it is not built.

When PostgreSQL arrives, the triggers need a Postgres equivalent and
the same tests must run against it.
