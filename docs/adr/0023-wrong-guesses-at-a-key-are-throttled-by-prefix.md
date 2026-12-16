# ADR-0023: Wrong guesses at a key are throttled by its prefix

- **Status:** Accepted
- **Date:** 2026-12-16
- **Traces to:** JD-R5, JD-P4

## Context

Nothing slowed a caller who kept presenting wrong keys. A key's secret is
256 random bits (ADR-0010), so guessing one is not a practical attack and
that length remains the protection. A service that checks credentials
should still bound how fast they can be tried, and how much noise a
broken client or a script can make.

The usual design counts failures per client address. Here the dashboard
and the API listen on the loopback address only (ADR-0015, ADR-0021), so
every caller has the same address. A budget per address would let one
misconfigured script lock out the agent and every reviewer at once.

A throttle must also not undo ADR-0010's uniform error. If only real keys
could be throttled, a 429 would tell a caller that a prefix exists.

## Decision

1. **Failures are counted per key prefix.** The prefix is the 8
   characters a key presents in clear. It names the one secret being
   guessed at; a guess under another prefix cannot succeed against it.
2. **Ten failures in sixty seconds, then the key is not looked at.**
   Further attempts with that prefix get status 429 and `Retry-After`
   until the oldest failure is a minute old. That includes the right key:
   a throttle that still checked every guess would limit nothing.
3. **Every failure of a well-formed key counts,** whatever its cause and
   whether or not the prefix exists, so being throttled says nothing that
   being refused did not. A malformed key has no prefix, can never be
   right, and is not counted.
4. **A success counts nothing and clears nothing.** Only the right key
   could clear its own prefix's count, so clearing would be safe. It is
   left out because nothing needs it: the count empties by itself within a
   minute.
5. **One counter, in memory,** shared by the dashboard's key sign-in and
   the REST API in the one process that serves both. At most 10,000
   prefixes are tracked; past that the one tracked longest is dropped.

## Consequences

One key under attack does not stop another key working, and people
already signed in are not affected.

Someone who knows a key's prefix can keep its holder out by sending ten
wrong keys a minute. Prefixes appear in the operator's log and the
administrator's list, never in a response. The way out is a new key,
which has a new prefix.

A restart clears the counts. The MCP server and the command line are not
covered and do not need to be: each reads its key from the environment
once, at start.

## Alternatives rejected

- **A budget per client address.** One address for every caller.
- **Sleeping on each failure.** It holds a worker thread per guess, which
  exhausts the server more cheaply than the guesses did.
- **Locking a key until an administrator acts.** Anyone who learned a
  prefix could disable its holder indefinitely.
- **Letting the right key through while throttled.** Then every guess is
  still checked.
- **Counting in the database.** A flood of guesses would become a flood
  of writes.

## Enforced by

- `GuessLimit` and `authenticate_throttled` in
  `src/countersign/auth/throttle.py`; `acting` and the `Throttled` handler
  in `src/countersign/api/app.py`; `sign_in` in
  `src/countersign/auth/sessions.py` and `sign_in_page` in
  `src/countersign/web/app.py`, which makes the one counter both use.
- `tests/test_auth_throttle.py`:
  `test_the_eleventh_wrong_guess_is_refused_without_looking`,
  `test_the_right_key_is_refused_too_while_its_prefix_is_throttled`,
  `test_another_key_still_works_while_one_is_throttled`,
  `test_an_invented_prefix_is_throttled_exactly_like_a_real_one`,
  `test_every_reason_a_well_formed_key_fails_counts`,
  `test_a_malformed_key_is_refused_and_never_counted`,
  `test_cycling_through_prefixes_cannot_grow_the_table` and
  `test_many_threads_guessing_at_once_are_counted_exactly`.
- Through HTTP, `tests/test_api_throttle.py` and
  `tests/test_web_throttle.py`, among them
  `test_the_dashboard_and_the_api_share_one_budget`.

## Known gaps

- This stops no realistic attack by itself: the key's length does that.
  It bounds the rate and the noise.
- A holder can be kept out by someone who knows their prefix, as above.
- The counts are per process and are lost on restart.
- The budget is fixed in code. There is no setting.
- It limits wrong keys only. Nothing limits requests in general, and a
  caller cycling through invented prefixes is never throttled, though no
  such guess can succeed.
