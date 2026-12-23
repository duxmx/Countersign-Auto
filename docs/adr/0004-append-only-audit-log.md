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
- Migration 0010: trigger `audit_log_no_replace`. SQLite does not fire delete
  triggers when `INSERT OR REPLACE` removes a row, unless
  `recursive_triggers` is on, so an entry could be overwritten under its own
  id. The same gap is closed on every table that refuses DELETE:
  `extractions`, `assessments`, `proposed_actions`, `installation` and
  `principal_identities`. Tests: `tests/test_db_no_replace.py`.

## Known gaps

The triggers stop mistakes and casual edits, not a determined administrator:
anyone with a database shell can drop a trigger first and then edit the
table. The Context's "anyone with a database shell" holds only for someone
who does not do that. Tamper evidence, such as chaining each entry to the
hash of the one before, would make such an edit detectable; it is not built.

`principals`, `api_keys`, `enrolment_codes` and `web_sessions` restrict what
an UPDATE may change but do not refuse DELETE, and a raw `INSERT OR REPLACE`
can still get around those restrictions. No code here issues one.

When PostgreSQL arrives, the triggers need a Postgres equivalent and
the same tests must run against it.
