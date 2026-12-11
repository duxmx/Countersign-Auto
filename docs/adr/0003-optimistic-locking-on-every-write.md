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

- M1: every UPDATE in `src/countersign/db/` states the version (and, for
  actions, the status) it expects, and raises `ConflictError` or
  `NotFoundError` when nothing matches. Tests: a stale-version test for each
  of `set_request_status`, `decide_action` and `mark_executed`;
  `test_two_reviewers_race_and_exactly_one_wins` (threaded, ten rounds);
  `test_every_update_statement_is_version_checked`, which scans every SQL
  string in `src/` and is itself tested by `test_update_scan_flags_what_it_should`.

## Known gaps

SQLite admits one writer at a time, so the race test proves that the losing
reviewer is refused by the version check, not that two writes ran in
parallel. The scan test reads SQL string literals; SQL assembled at run time
from variables would escape it.
