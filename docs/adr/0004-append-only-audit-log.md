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

- Planned in M1: the triggers, and tests that attempt an UPDATE and a DELETE
  and expect both to fail.

## Known gaps

None yet. When PostgreSQL arrives, the triggers need a Postgres equivalent and
the same tests must run against it.
