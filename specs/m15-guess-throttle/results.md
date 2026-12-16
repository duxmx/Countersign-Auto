# M15: Throttling wrong guesses at a key - Results

Written after the work, before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M15-REQ-01a a failed well-formed key counts, at the dashboard and the API | yes | `test_the_eleventh_wrong_guess_is_refused_without_looking`, `test_the_dashboard_and_the_api_share_one_budget` |
| M15-REQ-01b whether or not the prefix exists, whatever the reason | yes | `test_an_invented_prefix_is_throttled_exactly_like_a_real_one`, `test_every_reason_a_well_formed_key_fails_counts`, `test_an_invented_key_is_throttled_with_the_same_answer_as_a_real_one` |
| M15-REQ-01c a malformed key is not counted | yes | `test_a_malformed_key_is_refused_and_never_counted`, `test_no_key_and_malformed_keys_are_never_throttled`, `test_a_malformed_key_is_never_throttled` |
| M15-REQ-01d a success counts and clears nothing | yes | `test_a_success_counts_nothing_and_clears_nothing` |
| M15-REQ-02a 429 with `Retry-After` after ten in sixty seconds | yes | `test_the_budget_is_ten_a_minute`, `test_the_throttle_lifts_as_the_oldest_failure_ages_out`, `test_the_eleventh_wrong_key_gets_a_429_problem_with_retry_after`, `test_the_eleventh_wrong_key_gets_the_page_with_a_429` |
| M15-REQ-02b the right key waits too | yes | `test_the_right_key_is_refused_too_while_its_prefix_is_throttled`, `test_the_right_key_waits_too_and_works_again_after_the_window`, `test_the_right_key_starts_no_session_until_the_window_passes` |
| M15-REQ-02c other prefixes are unaffected | yes | `test_another_key_still_works_while_one_is_throttled`, `test_one_key_under_attack_does_not_stop_another`, `test_another_persons_key_still_signs_in`, `test_someone_already_signed_in_is_not_affected`, `test_health_needs_no_key_and_is_never_throttled` |
| M15-REQ-02d a problem from the API, the page from the dashboard | yes | the two "eleventh wrong key" tests; `docs/openapi.json` carries the 429 and the contract test keeps it equal to the served one |
| M15-REQ-02e logged by prefix, never by key | yes | `test_a_throttled_attempt_is_logged_by_prefix_never_by_key` |
| M15-REQ-03a in memory, safe from worker threads | yes | `test_many_threads_guessing_at_once_are_counted_exactly` |
| M15-REQ-03b at most 10,000 prefixes | yes | `test_cycling_through_prefixes_cannot_grow_the_table`, `test_a_prefix_is_forgotten_once_its_failures_age_out` |
| M15-REQ-03c time is a parameter | yes | every test moves a fake clock; none sleeps |
| M15-REQ-04a documentation | yes | ADR-0023; `SECURITY.md`, deployment guide, API guide and contract, user guide, architecture, README, traceability |

The suite grew from 1496 to 1526 tests.

I also ran it by hand against `countersign web` on a scratch database,
with curl: ten wrong keys under the auditor's prefix each got 401, the
eleventh 429; the auditor's right key then got 429 with `Retry-After: 59`
from the API and 429 from the dashboard's sign-in; the reviewer's key
still got 200. The server's log held three "authentication throttled"
lines and no key.

## Where the plan changed, and why

- **The API and the dashboard landed in one commit,** not one each. They
  meet in the app factory that makes the shared counter, and splitting
  that file across two commits would have left the first one untested as
  it stood.
- **Why a success clears nothing.** I first wrote that clearing would let
  the holder of one key reset the count for another. That is wrong: only
  the right key for a prefix can succeed under it. The rule stays, for
  the plainer reason that nothing needs clearing when the count empties
  within a minute, and ADR-0023 says that instead.

## What was learned

- The textbook design, a budget per address, would have been a
  self-inflicted outage on loopback. Asking "who shares this key?" of the
  counter decided the design before any code.
- The uniform error is easy to break from the side. A throttle that only
  applied to real prefixes would have answered the question the 401 is
  built not to answer.

## Known gaps carried forward

- This bounds the rate and the noise. The key's length is what stops
  guessing, and the docs say so.
- Someone who knows a prefix can keep its holder out, ten requests a
  minute; the way out is a new key.
- Counts are per process and lost on restart. The budget is not
  configurable.
