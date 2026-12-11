# M1: Data layer - Design

- **Status:** Shipped (frozen)
- **Implements:** M1-REQ-01 to M1-REQ-06

## Approach

**Storage.** SQLite through the standard library `sqlite3` module, so M1 adds
no runtime dependency. Each connection sets `journal_mode=WAL`,
`foreign_keys=ON` and a `busy_timeout`, so a writer waits briefly for another
writer instead of failing at once.

**Layout.**

```
src/countersign/db/
  __init__.py        public API re-exported
  connection.py      connect(), transaction(), migrate()
  migrations/
    0001_initial.sql tables, indexes, triggers, CHECK constraints
  errors.py          ConflictError, NotFoundError, SchemaTooNewError
  models.py          frozen dataclasses for rows; status enums
  requests.py        ingest_request(), get_request(), set_request_status()
  actions.py         propose_action(), decide_action(), mark_executed(),
                     list_pending_actions()
  audit.py           append_audit(), list_audit()
```

**Migrations.** Numbered `.sql` files, applied in order. The current version
lives in SQLite's `PRAGMA user_version`. Each migration and its version bump
run in one transaction, so a failed migration leaves the old version intact.
A database newer than the code is refused rather than guessed at.

**Schema (migration 0001).**

| Table | Key columns | Notes |
|---|---|---|
| `vendor_requests` | `id`, `source_message_id` UNIQUE, `sender`, `subject`, `body`, `received_at`, `status`, `version`, `created_at`, `updated_at` | `status` in `received`, `in_review`, `closed` |
| `proposed_actions` | `id`, `request_id` FK, `kind`, `payload` (JSON), `status`, `proposed_by`, `decided_by`, `decided_at`, `decision_note`, `version`, `created_at`, `updated_at` | `status` in `pending`, `approved`, `rejected`, `executed` |
| `audit_log` | `id`, `occurred_at`, `actor`, `action`, `entity_type`, `entity_id`, `detail` (JSON) | INSERT only |

Constraints on `proposed_actions`:

- `CHECK (decided_by IS NULL OR decided_by <> proposed_by)` (REQ-06a).
- `CHECK` that `pending` rows have no decider and decision time, and every
  other status has both (REQ-06b).
- `CHECK (json_valid(payload))`.

Indexes:

- `ix_actions_queue ON proposed_actions(status, created_at, id)`: the queue
  query filters on status and orders by creation time, with `id` as a
  tiebreak, so the index serves both the filter and the order (REQ-05).
- `ix_actions_request ON proposed_actions(request_id)`: SQLite does not index
  foreign keys automatically.
- `ix_audit_entity ON audit_log(entity_type, entity_id, id)`: the history of
  one record, for the dashboard later.

Triggers: `BEFORE UPDATE` and `BEFORE DELETE` on `audit_log`, each
`RAISE(ABORT, 'audit_log is append-only')` (REQ-04a, 04b).

**Version-checked writes.** Every update has the form

```sql
UPDATE proposed_actions
   SET status = ?, decided_by = ?, ..., version = version + 1
 WHERE id = ? AND version = ? AND status = 'pending'
```

When no row changes, the function looks the row up once: missing means
`NotFoundError`, present means `ConflictError` carrying the current version.
Callers pass the version they read; nothing reads and writes on the caller's
behalf.

**Transactions.** Connections run in autocommit mode, and a `transaction()`
context manager issues `BEGIN IMMEDIATE`, so a write transaction takes the
write lock at the start rather than failing halfway when it tries to upgrade.
If a transaction is already open, `transaction()` joins it, so later
milestones can group several calls into one unit. Every state-changing
function writes its audit entry inside the same transaction (REQ-04c).

**Rows.** Frozen dataclasses, not pydantic: nothing here crosses a trust
boundary. Timestamps are UTC ISO-8601 strings, which sort correctly as text.

## Decisions

- **Only M1's tables now.** API keys, extracted facts, tiers, questionnaires
  and tickets arrive as migrations in the milestones that define them. The
  earlier plan created them all here; that would have meant designing columns
  before the work that uses them.
- **Raw SQL, no ORM.** The posting asks for SQL basics (JD-Q3), and every
  statement in the data layer should be readable and explainable in an
  interview. An ORM would also hide the UPDATE statements the scan test checks.
- **The database backs ADR-0001.** The CHECK on `decided_by <> proposed_by`
  costs one line and holds even for raw SQL. The permission checks in M2 and
  M6 remain the main guarantee; this is the floor under them.
- **The UPDATE scan covers all of `src/`, not only `db/`,** so a later module
  cannot write SQL that sidesteps the rule unnoticed.

## Alternatives considered

| Option | Why not |
|---|---|
| All six tables in M1 | Columns guessed three milestones early; migrations show schema change better |
| SQLAlchemy | Hides the SQL the posting asks to see, and the UPDATEs the scan test must find |
| Pessimistic locking (`SELECT ... FOR UPDATE`) | SQLite has no row locks; optimistic locking is also what a web dashboard needs, since a reviewer reads, thinks, then writes |
| Audit log append-only in code only | What the previous prototype did; ADR-0004 rejects it |
| Separate migration tool (Alembic) | A dependency for a handful of SQL files; `user_version` is enough here |

## Risks and open questions

- **The race test cannot prove parallel writes.** SQLite allows one writer at
  a time, so two threads are serialized by the database. The test still
  proves the point that matters: both reviewers read version 1, both try to
  write, and the second is refused by the version check rather than
  overwriting. A deterministic stale-version test sits beside it so the
  guarantee does not rest on thread timing.
- **Triggers stop mistakes, not a determined administrator.** Anyone with a
  database shell can drop a trigger. ADR-0004's context sentence suggests the
  triggers hold against "anyone with a database shell"; that is true only for
  someone who does not drop them first. This goes into ADR-0004's known gaps.
  Tamper evidence (hash chaining) is a possible later step.
- **Adding a status later means rebuilding a table.** SQLite cannot alter a
  CHECK constraint in place, so a new action status (for example `failed` in
  M5) needs a table-rebuild migration. Accepted: it is a standard SQLite
  pattern, and guessing statuses now is worse.
- `RETURNING` needs SQLite 3.35 or newer. Local is 3.45; CI's Python builds
  ship newer. A test asserts the minimum so an old build fails clearly.

## Verification

| Requirement | How it is shown |
|---|---|
| M1-REQ-01 | `test_empty_database_gets_current_schema`, `test_migrate_twice_changes_nothing`, `test_newer_schema_is_refused`, `test_connection_enforces_foreign_keys_and_wal` |
| M1-REQ-02 | `test_duplicate_source_message_is_ignored`, `test_unique_constraint_holds_for_raw_sql` |
| M1-REQ-03 | a stale-version test per update function, `test_two_reviewers_race_and_exactly_one_wins`, `test_every_update_statement_is_version_checked`, `test_update_of_missing_row_is_not_found` |
| M1-REQ-04 | `test_audit_update_is_rejected`, `test_audit_delete_is_rejected`, `test_failed_audit_write_rolls_back_the_change` |
| M1-REQ-05 | `test_queue_lists_pending_oldest_first`, `test_queue_query_uses_index_without_sort` |
| M1-REQ-06 | `test_database_rejects_self_approval`, `test_pending_action_cannot_carry_a_decision` |
