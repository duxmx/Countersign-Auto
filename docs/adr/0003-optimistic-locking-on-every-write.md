# ADR-0003: Optimistic locking on every write to a mutable row

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-R4

## Context

Several reviewers can work the approval queue at once. Read-then-write lets
two reviewers both see an action as pending and both approve it, producing two
tickets. The previous prototype locked its main updates but left two writes
unguarded (setting the risk tier, and marking an action executed), which was
harmless only while nothing ran concurrently with them.

## Decision

Every mutable row carries a `version` column. **Every** UPDATE states the
version (and, where it matters, the status) it expects in its WHERE clause,
and raises a conflict error when no row matches. There are no exceptions for
writes that "cannot race today".

## Consequences

Every caller carries the version it read and handles the conflict, usually by
re-reading and showing the current state.

## Enforced by

- Planned in M1: a conflict test for every update function, including a
  threaded test where two approvals race and exactly one wins, and a test that
  scans the data layer for any UPDATE without a version condition.

## Known gaps

None yet.
