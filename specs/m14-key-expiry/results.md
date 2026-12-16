# M14: Key expiry - Results

Written after the work, before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M14-REQ-01a a key expires after 90 days, or 1 to 365 on request | yes | `test_a_key_expires_ninety_days_after_it_is_issued`, `test_the_issuer_can_choose_a_shorter_or_longer_life`, `test_a_life_outside_one_day_to_a_year_is_refused_and_writes_nothing`, `test_issuing_prints_the_expiry_and_takes_a_lifetime`, `test_a_lifetime_outside_one_day_to_a_year_issues_nothing` |
| M14-REQ-01b the database refuses a key with no expiry | yes | `test_the_database_refuses_a_key_with_no_expiry` (a `NOT NULL` column) |
| M14-REQ-01c the expiry cannot change | yes | `test_the_database_refuses_any_change_to_an_expiry` (raw SQL, a later date and none) |
| M14-REQ-01d existing keys get 90 days from the upgrade | yes | `test_keys_from_before_the_upgrade_get_ninety_days_from_the_upgrade`, which also checks the session pointing at the key survives the rebuild |
| M14-REQ-02a an expired key fails like any other; the log says why | yes | `test_a_key_works_until_its_expiry_and_not_from_it`, `test_an_expired_key_fails_like_any_other_and_the_log_says_why` |
| M14-REQ-02b on every entry point | yes | `test_the_rest_api_refuses_an_expired_key_like_an_unknown_one`, `test_the_mcp_server_does_not_start_under_an_expired_key`, `test_the_command_line_refuses_an_expired_administrator_key`, `test_the_dashboard_does_not_sign_in_an_expired_key` |
| M14-REQ-02c a key session ends with its key | yes | `test_a_session_ends_when_its_key_expires` |
| M14-REQ-03a issuing prints the expiry | yes | `test_init_says_when_its_keys_expire`, `test_issuing_prints_the_expiry_and_takes_a_lifetime` |
| M14-REQ-03b the list shows and marks expiry | yes | `test_the_list_shows_each_keys_expiry_and_marks_the_urgent_ones`, `test_a_revoked_key_is_listed_as_revoked_not_by_its_expiry` |
| M14-REQ-03c the audit entry records the expiry | yes | `test_the_audit_entry_for_an_issued_key_records_its_expiry` |
| M14-REQ-04a the lockout rule counts working keys | yes | `test_an_expired_key_is_not_a_second_way_in`, `test_a_key_about_to_expire_still_counts_until_it_does` |
| M14-REQ-04b revoking your own expired key is allowed | yes | `test_a_principal_can_revoke_its_own_expired_key` |
| M14-REQ-05a recovery when no administrator can act | yes | `test_recovery_restores_an_administrator_once_every_admin_key_has_expired`, `test_a_revoked_or_deactivated_administrator_key_does_not_block_recovery`, `test_recover_restores_the_administrator_whose_key_expired` |
| M14-REQ-05b refused otherwise, writing nothing | yes | `test_recovery_is_refused_while_an_administrator_key_works`, `test_recovery_works_once_then_the_recovered_key_closes_it`, `test_recovery_issues_only_to_an_active_administrator`, `test_recover_is_refused_while_an_administrator_key_works`, `test_recover_gives_a_key_only_to_an_administrator_that_exists` |
| M14-REQ-05c one transaction | yes | `test_a_failed_recovery_leaves_no_key_behind` |
| M14-REQ-05d an actor no principal can have | yes | `test_no_principal_can_be_named_like_the_recovery_actor`, and the audit assertions in the recovery tests |
| M14-REQ-06a documentation | yes | ADR-0022; evidence added to ADR-0010, ADR-0015 and ADR-0017, whose status now points to ADR-0022; deployment guide, `SECURITY.md`, README, architecture, traceability |

The suite grew from 1450 to 1496 tests. I also ran the commands by hand
on a scratch database: `init` printed the expiry, `keys issue --days 7`
issued a seven-day key that the list marked as expiring soon,
`--days 400` was refused with exit 1, and `keys recover` was refused
while the administrator's key worked. I did not run recovery by hand to
success, because that needs a key that has really expired; the tests do
it by issuing the old key with an earlier clock.

## Where the plan changed, and why

- **The migration rebuilds the table.** The plan added a nullable column,
  filled it with an `UPDATE` and refused a missing expiry with a trigger.
  The test that keeps every `UPDATE` in the source version-checked
  (ADR-0003) refused the backfill. It was right to: the scan has no
  exceptions, and adding the first one for my own convenience would
  weaken it. A rebuild needs no `UPDATE` and gives a real `NOT NULL`
  column, so the trigger for a missing expiry was never needed.
- **The rebuild had to be reordered.** My first rebuild made the new table
  beside the old one and renamed it into place. It failed on a database
  with a session pointing at a key: SQLite settles a deferred reference
  when the parent row is inserted, not when a table is renamed. The
  migration now copies the keys aside, drops and recreates `api_keys`
  under its own name, and inserts the keys back with their ids.
- **ADR-0017 is superseded in part, not just extended.** The plan treated
  expiry as an addition. ADR-0017 says an administrator's access ends
  only by deactivation or by losing its last key, which stopped being
  true, so its status now says so and points to ADR-0022.
- **`bootstrap_admin` takes the time as a parameter.** Not planned. The
  command-line recovery test needs an administrator whose only key has
  expired, and the expiry cannot be edited afterwards, by design.

## What was learned

- The version-check scan caught a write I had reasoned was harmless. That
  is the kind of write its docstring says it exists for.
- Making the expiry immutable forced every test to pass the clock in
  instead of editing a row. The tests are plainer for it, and none
  sleeps.
- The existing lockout rule had a hole that only expiry could open: it
  counted unrevoked keys, so an expired key would have let the last
  working one be revoked. Writing the test for the new feature found it
  before the feature shipped.

## Known gaps carried forward

- Nothing warns before a key expires; the list marks one within 14 days.
- A scheduled agent stops when its key expires. That is the intent, and
  it is also an outage for whoever forgot.
- Recovery is as protected as the database file.
- The container prints its demo keys once, on first start. After 90 days
  they have expired; `keys recover admin` inside the container, or a new
  volume, brings the demo back. I have not run that in a container.
- No lifetime policy per role, and no configuration setting for the
  default.
