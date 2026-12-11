# M1: Data layer - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M1-REQ-01 Schema created and versioned by code | yes | `db/connection.py`, `db/migrations/0001_initial.sql`; `tests/test_db_schema.py`, including `test_newer_schema_is_refused` and `test_failed_migration_leaves_the_previous_version` |
| M1-REQ-02 Idempotent ingestion | yes | `ingest_request`; `test_duplicate_source_message_is_ignored`, `test_unique_constraint_holds_for_raw_sql` |
| M1-REQ-03 Version-checked writes | yes | stale-version tests for all three update functions; `test_two_reviewers_race_and_exactly_one_wins` (ten rounds per run, and 20 extra runs locally with no failure); `test_every_update_statement_is_version_checked` finds 3 UPDATEs, all guarded |
| M1-REQ-04 Append-only audit log | yes | triggers in migration 0001; `test_audit_update_is_rejected`, `test_audit_delete_is_rejected`, two rollback tests |
| M1-REQ-05 Indexed approval queue | yes | `list_pending_actions`; plan is `SEARCH proposed_actions USING INDEX ix_actions_queue (status=?)`, with a control test that drops the index and sees a temporary sort |
| M1-REQ-06 Database refuses self-approval | yes | named constraints `no_self_approval` and `decision_matches_status`; `test_database_rejects_self_approval`, `test_pending_action_cannot_carry_a_decision`, `test_decided_action_must_name_its_decider` |

Suite: 54 passed, 1 skipped (the M0 credential test, which has no cases
until M3). A fresh clone from GitHub passes `pytest`, `ruff check` and
`ruff format --check`. CI on the branch head: lint, test (Python 3.11) and test (Python 3.13) all green.

## Where the plan changed, and why

- **Only three tables.** The plan going in already narrowed M1 from six tables
  to the three its invariants need; the rest arrive as migrations later.
- **Constraints were named during T04.** Unnamed, a self-approval surfaced as
  a generic `CHECK constraint failed`. Naming `no_self_approval` lets
  `decide_action` raise a specific `SelfApprovalError`, a new error class not
  in the design. Migration 0001 was edited to do this, which is allowed only
  because it had not merged.
- **A conflict can happen at the current version.** The design treated a
  conflict as a newer version. Deciding an already-decided action, or
  executing one that was never approved, matches the version but not the
  status. `ConflictError` now carries the current status and says which case
  it was.
- **Extra tests beyond the plan:** a failed migration leaves the old version;
  a nested `transaction()` joins the outer one; the UPDATE scanner and the
  query-plan check each have a control, so a pass cannot be vacuous.
- **A claim was corrected.** Filling in ADR-0004's evidence showed that its
  context, and the README, implied the triggers stop anyone with a database
  shell. They do not stop someone who drops them first. The README now claims
  only what the database rejects, and ADR-0004 records the gap.

## What was learned

- Writing the `Enforced by` sections is where overclaims surface: stating the
  exact test forced the question of what the test does not show.
- A version check alone is not the whole rule. Version and status together
  make "execute only what was approved" a database fact, not a code habit.
- A test of a guard needs a control. The plan check and the UPDATE scan
  would both pass silently if they looked in the wrong place.

## Known gaps carried forward

- The race test cannot show parallel writes; SQLite serializes writers
  (ADR-0003 known gaps).
- The UPDATE scan reads string literals; SQL built from variables at run time
  would escape it.
- The audit triggers can be dropped by an administrator; no tamper evidence
  (ADR-0004 known gaps).
- Principals are free-text identifiers until M2 adds API keys; nothing yet
  checks that a principal exists.
- ADR-0001 rules 1 and 3 (permissions, the gate before external systems)
  land in M2 and M6.
- Adding an action status later (for example `failed` in M5) needs a
  table-rebuild migration, because SQLite cannot alter a CHECK in place.
