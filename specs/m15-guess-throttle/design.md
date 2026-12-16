# M15: Throttling wrong guesses at a key - Design

- **Status:** Shipped (frozen)
- **Implements:** M15-REQ-01 to M15-REQ-04

## Approach

### The counter

`src/countersign/auth/throttle.py`:

```python
class GuessLimit:
    def __init__(self, *, limit=10, window=60.0, max_tracked=10_000, clock=time.monotonic)
    def retry_after(self, prefix: str) -> int | None   # seconds to wait, or None if allowed
    def failed(self, prefix: str) -> None
```

A dictionary from prefix to a deque of failure times, behind a lock.
Each call first drops times older than the window. `retry_after` returns
the whole seconds until the oldest remaining failure leaves the window,
rounded up, when the deque is full. The dictionary keeps insertion order,
so dropping the oldest tracked prefix is `next(iter(...))`.

`time.monotonic`, not the wall clock: a clock set back must not extend or
cancel a throttle.

### One guarded check

```python
def authenticate_throttled(limit, conn, raw_key, *, now=None) -> tuple[Principal, int]
```

in the same module:

1. `parse_prefix(raw_key)`. None: call `authenticate_key`, which refuses
   it as malformed. Nothing is counted.
2. `limit.retry_after(prefix)` is not None: log and raise `Throttled`,
   carrying the seconds. The database is not read.
3. `authenticate_key`. On `AuthenticationError`: `limit.failed(prefix)`,
   then re-raise.

`Throttled` is not an `AuthenticationError`: callers must choose to
answer 429, and one that forgot would fail loudly, not answer 401.

### Where it is used

- `create_app` makes one `GuessLimit` and gives it to both the dashboard
  and the mounted API, so a prefix has one budget across them.
- Dashboard: `sessions.sign_in` takes the limit and calls the guarded
  check. `sign_in_page` answers `Throttled` with the sign-in page, status
  429, `Retry-After`, and the message "Too many wrong keys. Wait a minute
  and try again."
- API: `acting` calls the guarded check. A handler turns `Throttled` into
  a 429 problem with `Retry-After`. The OpenAPI contract gains the 429
  response wherever 401 is declared.

## Decisions

- **By prefix, not by address.** Everything is on loopback, so an address
  names nobody. A prefix names the one secret being guessed at, and
  guesses at other prefixes cannot succeed against it.
- **Unknown prefixes are counted too.** Otherwise a 429 would mean "this
  prefix exists", which the uniform error exists to hide.
- **In memory.** A restart clears it. Writing every wrong guess to the
  database would turn a flood of guesses into a flood of writes.
- **A fixed budget.** 10 a minute is far above a person mistyping and far
  below anything that helps a guesser. No setting until someone needs one.

## Alternatives considered

| Option | Why not |
|---|---|
| A budget per client address | One address for every caller on loopback: one bad script locks everyone out. |
| Slow each failure down with a sleep | It holds a worker thread per guess, which is a cheaper way to exhaust the server than the guesses were. |
| Lock a key after N failures until an administrator acts | Anyone who learns a prefix could disable its holder indefinitely. |
| Check the key anyway and let the right one through | Then every guess is still checked, and nothing is limited. |
| A rate-limiting library | A dependency for forty lines, and most are keyed by address. |

## Risks and open questions

- **Someone who knows a key's prefix can keep its holder out**, ten
  requests a minute. Prefixes appear in the operator's log and the
  administrator's list, not in any response. The way out is a new key,
  which has a new prefix. Written down in ADR-0023.
- **The honest size of the benefit.** With 256-bit secrets this stops no
  realistic attack by itself. It bounds noise and removes "nothing slows a
  caller down" from the limits. The docs must not claim more.

## Verification

| Requirement | How it is shown |
|---|---|
| M15-REQ-01 | Unit tests on the counter and the guarded check: existing and invented prefixes, every failure reason, malformed keys, success |
| M15-REQ-02 | The eleventh attempt through the API and through the dashboard; the right key refused while throttled; another key still working; the header; the log |
| M15-REQ-03 | A fake clock; the table size after 10,001 prefixes; a threaded hammer on one prefix |
| M15-REQ-04 | The docs, the contract test, the traceability row |
