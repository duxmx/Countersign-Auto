# M14: Key expiry - Design

- **Status:** Shipped (frozen)
- **Implements:** M14-REQ-01 to M14-REQ-06

## Approach

### Schema: migration 0009

```sql
PRAGMA defer_foreign_keys = ON;
CREATE TABLE api_keys_moving AS SELECT ..., <now + 90 days, in the stored format> FROM api_keys;
DROP TABLE api_keys;
CREATE TABLE api_keys (... , expires_at TEXT NOT NULL);
INSERT INTO api_keys SELECT ... FROM api_keys_moving;
DROP TABLE api_keys_moving;
CREATE TRIGGER api_keys_expiry_is_fixed BEFORE UPDATE OF expires_at ON api_keys ... RAISE(ABORT)
```

SQLite cannot add a `NOT NULL` column without a constant default, so the
table is rebuilt inside the migration's transaction. The schema itself
then refuses a key with no expiry. Sessions reference `api_keys`; their
checks are deferred to the commit, and each key going back in under its
old id satisfies the references that pointed at it. The migration test
checks that with a session pointing at a key.

Timestamps are stored as UTC ISO-8601 text with microseconds, which sorts
as text, so "expired" is a string comparison like the session check.

### Data layer

- `issue_key(conn, principal_id, *, actor, lifetime_days=90, now=None)`.
  A lifetime outside 1 to 365 is a `DataError`.
- `ApiKey.expires_at`, and `ApiKey.working(at)`: not revoked and not
  expired. One definition, used by the list, the lockout rule and
  recovery.
- `authenticate_key(conn, raw_key, *, now=None)` refuses with reason
  `expired` after the hash matches and before the revoked check order
  matters to nobody outside: the caller sees one error either way.
- `live_key_count` becomes `working_key_count(conn, principal_id, at)`.
- `current_session` adds the key's expiry to its join condition.

`now` is a parameter wherever time decides, so tests move the clock
instead of sleeping, as the session tests already do.

### Lockout rule

`ops.revoke_key` refuses when the key is the acting principal's own, is
working, and is its only working key. An expired key is not working, so
revoking it is tidying up and is allowed.

### Recovery

`principals.recover_admin_key(conn, *, name, now=None)`, unguarded like
`bootstrap_admin`, inside one transaction:

1. Any active administrator with a working key: raise `RecoveryRefused`.
2. `name` is not an active administrator: raise `RecoveryRefused`.
3. Issue a key, and append `api_key.recovered` with the actor
   `local-recovery!`. The `!` is outside the characters a principal's name
   may use, so no principal can be mistaken for it.

On the command line it is `keys recover <name>`, the one `keys` command
that reads no key from the environment.

### Command line

- `keys issue <name> [--days N]` and `principals add <name> --role R
  [--days N]`.
- Issuing prints `Expires 2027-03-16 09:12 UTC.` after the key.
- `principals list` adds `expires <when>` to each key line, then
  `EXPIRED` or `expires soon` where it applies. A revoked key shows its
  revocation as now.

## Decisions

- **Ninety days by default, a year at most.** Long enough that a
  scheduled agent is not re-keyed monthly, short enough that a forgotten
  copy dies within a quarter.
- **No everlasting keys, for software or for administrators.** An
  exemption would be the one key most worth stealing.
- **Recovery needs the database file, not a secret.** Anyone who can run
  it can already edit the database directly. The command is narrower than
  that access, and it leaves an audit entry where an edit would not.

## Alternatives considered

| Option | Why not |
|---|---|
| Administrator keys never expire | The most powerful key would be the only everlasting one. |
| Let `init` run again when every administrator key has expired | It would create a second, unaccountable administrator instead of restoring a known one. |
| Extend an expiring key in place | A leaked copy would be extended with it. A new key is the point of a lifetime. |
| Expire existing keys from their issue date on migration | An installation older than the lifetime would lose every key in the upgrade. |
| A sweeper that revokes expired keys | Nothing to run on a schedule: the check at use is exact, and the row already says when. |

## Risks and open questions

- **A scheduled agent stops when its key expires.** That is the feature,
  and also an outage. The list marks keys within 14 days; nothing pushes
  the warning. Written down as a known gap.
- **Recovery is a way in without a key.** It works only when no
  administrator could have objected, and it is audited. ADR-0022 records
  the reasoning.
- **The clock.** Expiry trusts the machine's clock, as sessions do.

## Verification

| Requirement | How it is shown |
|---|---|
| M14-REQ-01 | Tests on issue, the two triggers, and the migration run against a database at version 8 holding keys |
| M14-REQ-02 | Authentication and session tests with the clock moved past the expiry; one test per entry point |
| M14-REQ-03 | Command-line tests on the printed expiry and the list; the audit detail |
| M14-REQ-04 | Key management tests: an expired key beside the last working one |
| M14-REQ-05 | Recovery refused while an administrator key works and allowed after; nothing written on refusal; the audit actor |
| M14-REQ-06 | The docs, and the traceability rows |
