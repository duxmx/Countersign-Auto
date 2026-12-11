# M5: Email and ticketing connectors - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R2, JD-Q2, JD-R5
- **Related ADRs:** ADR-0002, ADR-0006, ADR-0010, ADR-0011 (new)

## Problem

Countersign so far works on data handed to it. Vendor onboarding happens in
a mailbox and a service-management tool, so the system has to read requests
from one and open tickets in the other (JD-R2), over REST and JSON (JD-Q2).

Talking to other systems brings failure modes the core never had. A call can
time out, be throttled, or fail after the other side already acted on it. A
naive retry then sends the vendor two questionnaires or opens two tickets.
Credentials appear for the first time beyond the optional Claude key, and
they must never reach a log. And with no operational log, nobody can see
which call failed or why (JD-R5; the gaps ADR-0010 and M3 recorded).

The reviewer, CI and the test suite have no accounts on either system, and
this project spends nothing (ADR-0006). The live connectors must therefore be
fully exercised without a live system, and say plainly that they never met
one.

## Requirements

### M5-REQ-01: One interface per kind of system

THE SYSTEM SHALL define a `Mailbox` and a `TicketSystem` interface, each with
a mock and a live implementation that pass the same contract tests.

- **M5-REQ-01a** `Mailbox`: fetch messages received since a time, oldest
  first; send a message.
- **M5-REQ-01b** `TicketSystem`: create a ticket; read a ticket's status.
- **M5-REQ-01c** Everything crossing the connector boundary is a validated
  pydantic model, and the services' own status codes are mapped to one
  `TicketStatus` enum.
- **M5-REQ-01d** One contract test suite runs against every implementation.

### M5-REQ-02: Mocks without credentials (ADR-0006)

- **M5-REQ-02a** With no credentials set, the registry returns the mocks.
- **M5-REQ-02b** With every variable of a service set, it returns that
  service's live connector, and building it makes no network call.
- **M5-REQ-02c** With only some of a service's variables set, it refuses to
  start and names the missing variables, never their values. A half-configured
  service never falls back to the mock silently.
- **M5-REQ-02d** Every new variable is listed in `CREDENTIAL_ENV_VARS`.

### M5-REQ-03: Retry only where a repeat is safe (ADR-0011)

- **M5-REQ-03a** Transient failures (connection failure, timeout, 429, 502,
  503, 504) are retried with capped exponential backoff and jitter, for a
  bounded number of attempts.
- **M5-REQ-03b** A `Retry-After` header is honoured. One longer than the
  policy allows ends the attempts instead of blocking.
- **M5-REQ-03c** Permanent failures (other 4xx) fail at once.
- **M5-REQ-03d** A call that changes something (sending mail, creating a
  ticket) is retried only when the request certainly was not acted on: the
  connection never opened, or the service answered 429 or 503. Any other
  failure raises `OutcomeUnknown` and is not repeated blindly.
- **M5-REQ-03e** Creating a ticket carries an idempotency key. After an
  unknown outcome the connector looks the key up before creating again, so a
  retry never opens a second ticket for the same action.
- **M5-REQ-03f** Every live HTTP call goes through one function that applies
  the retry policy, and a test fails if code elsewhere sends a request.

### M5-REQ-04: Errors that say what happened

- **M5-REQ-04a** Connector errors name the service and the operation, and
  say whether the call can be tried again later.
- **M5-REQ-04b** A response that does not match the expected shape raises a
  connector error, not a `KeyError` from deep inside.
- **M5-REQ-04c** No error message contains a credential.

### M5-REQ-05: Structured operational logging (JD-R5)

- **M5-REQ-05a** Logs can be emitted as one JSON object per line, with time,
  level, logger, event and context fields.
- **M5-REQ-05b** No credential reaches a log: sensitive fields are redacted
  by name, and live connectors never log headers or request bodies.
- **M5-REQ-05c** Every external call logs the service, operation, attempt,
  outcome, status code and duration.
- **M5-REQ-05d** A failed authentication is logged with the key prefix at
  most, never the key (closes an ADR-0010 gap).
- **M5-REQ-05e** An extractor fallback is logged with its reason (closes an
  M3 gap).
- **M5-REQ-05f** Library modules only create loggers; handlers are set up
  once, by the entry point.

### M5-REQ-06: Live connectors speak the documented REST APIs (JD-Q2)

- **M5-REQ-06a** Ticketing: the ServiceNow Table API, with basic
  authentication.
- **M5-REQ-06b** Mail: Microsoft Graph, with an app-only token from the
  client-credentials flow, reused until shortly before it expires; message
  listing follows `@odata.nextLink` pages.
- **M5-REQ-06c** Tests run each live connector against an in-memory emulator
  of its API, behind a mock transport, that checks method, path, headers and
  JSON body. No test opens a network connection.
- **M5-REQ-06d** The README and each live connector's docstring say it has
  been tested against an emulator written from the public documentation, not
  against a live instance.

### M5-REQ-07: Polling the inbox ingests each message once (ADR-0002)

- **M5-REQ-07a** A `poll_inbox` operation, guarded by `request.ingest`,
  fetches new messages and ingests each under its internet message ID.
- **M5-REQ-07b** Polling again, or a message delivered twice, creates
  nothing new, and the result says how many were new and how many repeats.
- **M5-REQ-07c** A message the connector cannot turn into an email (no
  sender, for example) is reported and logged, not dropped silently, and
  does not stop the rest of the batch.

## Out of scope

- Sending a questionnaire or opening a ticket as the result of an approved
  action. That is execution behind the approval gate, M6.
- Reading questionnaire answers back (later).
- A second ITSM backend, webhooks instead of polling (later).
- Retries for the Claude extractor. The Anthropic SDK already retries, and
  wrapping it again would multiply the attempts.
- Rate limiting our own callers, metrics, tracing (out of scope for the
  project).

## Invariants touched

- **ADR-0006** extended to every new integration (REQ-02).
- **ADR-0002** exercised end to end by polling (REQ-07).
- **ADR-0011** (new) recorded and enforced here (REQ-03).
- **ADR-0010** gap on failed authentication closed (REQ-05d).
