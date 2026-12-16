# M15: Throttling wrong guesses at a key - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R5, JD-P4
- **Related ADRs:** ADR-0006, ADR-0010, ADR-0015, ADR-0020, ADR-0023 (new)

## Problem

Nothing slows a caller who keeps presenting wrong keys (`SECURITY.md`
lists this as a limit). A key's secret is 256 random bits, so guessing it
is not a practical attack, and that length stays the real protection. A
service that checks credentials should still bound how fast they can be
tried: it is expected practice, it limits the noise a broken client or a
script can make in the log, and it costs little.

The obvious design, a budget per client address, is wrong here. The
dashboard and the API listen on the loopback address only, so every
caller has the same address: one misconfigured script would lock out the
agent, the reviewers and everyone else at once.

## Requirements

### M15-REQ-01: Wrong guesses at one key are counted

- **M15-REQ-01a** A well-formed key that fails authentication counts one
  failure against its prefix, at the dashboard's key sign-in and at the
  REST API.
- **M15-REQ-01b** It counts whether or not a key with that prefix exists,
  and whatever the reason it failed, so the throttle answers the same for
  a real key and an invented one (ADR-0010).
- **M15-REQ-01c** A malformed key is not counted: it has no prefix, and
  it can never be right.
- **M15-REQ-01d** A success counts nothing and clears nothing.

### M15-REQ-02: Past the budget, the key is not checked

- **M15-REQ-02a** After 10 failures within 60 seconds for one prefix, a
  further attempt with that prefix is refused with status 429 and a
  `Retry-After` header, without the key being looked at, until the oldest
  of those failures is 60 seconds old.
- **M15-REQ-02b** That holds for the right key too. A throttle that still
  checked every guess would limit nothing.
- **M15-REQ-02c** Other prefixes are unaffected: one key under attack
  does not stop another key working.
- **M15-REQ-02d** The REST API answers 429 as an RFC 9457 problem, like
  its other errors; the dashboard shows its sign-in page with a plain
  message.
- **M15-REQ-02e** A refused attempt is logged with the prefix, never the
  key.

### M15-REQ-03: The counter is bounded

- **M15-REQ-03a** The counts are held in memory, in the one process that
  serves both the dashboard and the API, and are safe to use from its
  worker threads.
- **M15-REQ-03b** At most 10,000 prefixes are tracked. Past that the
  oldest is dropped, so a caller cycling through invented prefixes cannot
  grow the table without limit.
- **M15-REQ-03c** Time is a parameter, so no test waits.

### M15-REQ-04: Documentation

- **M15-REQ-04a** ADR-0023, `SECURITY.md`, `docs/deployment.md`,
  `docs/api.md` with the OpenAPI contract, the README and
  `docs/traceability.md` are updated.

## Out of scope

- A limit on requests in general. This is about wrong credentials only.
- Enrolment codes. A sign-in already allows five tries at one, and each
  sign-in needs a fresh, real Microsoft login (M13-REQ-05c).
- The MCP server and the command line. Each reads its key from the
  environment once, at start; neither is a place to guess from.
- Counts that survive a restart or are shared between processes.
- Blocking by client address, for the reason above.

## Invariants touched

- **ADR-0006:** nothing here needs a credential or a service; the counter
  is a dictionary.
- **ADR-0010:** the uniform error holds. A throttled prefix is answered
  the same whether or not it exists, so the 429 leaks nothing the 401 did
  not.
