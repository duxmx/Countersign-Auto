# M5: Email and ticketing connectors - Design

- **Status:** Shipped (frozen)
- **Implements:** M5-REQ-01 to M5-REQ-07

## Approach

**Layout.**

```
src/countersign/
  logs.py              JSON formatter, redaction, configure_logging()
  retry.py             RetryPolicy, backoff with jitter, retry_call()
  connectors/
    __init__.py
    models.py          InboundEmail, OutboundEmail, TicketDraft, Ticket, TicketStatus
    errors.py          ConnectorError and its four kinds
    base.py            Mailbox and TicketSystem protocols
    http.py            HttpService: the one place a request is sent
    mock.py            MockMailbox, MockTicketSystem
    servicenow.py      ServiceNowTicketSystem (Table API)
    graph.py           GraphMailbox (Microsoft Graph)
    registry.py        Connectors, build_connectors(settings)
tests/fakes/           in-memory ServiceNow and Graph emulators
```

`logs.py` rather than `logging.py`, so the package never shadows the
standard library module.

**Errors.** `ConnectorError(service, operation, message)` with a `retryable`
flag, and four kinds:

| Error | Meaning | `retryable` |
|---|---|---|
| `ConnectorUnavailable` | transient failure, attempts used up | yes |
| `ConnectorRejected` | the service refused the request (4xx); carries the status | no |
| `OutcomeUnknown` | a change may or may not have happened | no |
| `UnexpectedResponse` | the reply did not have the documented shape | no |

**Retry.** `retry_call(fn, policy, *, should_retry, delay_hint, sleep, rand)`
calls `fn` up to `policy.attempts` times. The delay before attempt *n* is full
jitter, `rand() * min(cap, base * 2**n)`, unless the failure carried a
`Retry-After`, which is used as given. A `Retry-After` above
`policy.max_retry_after` stops at once. `sleep` and `rand` are parameters, so
tests run instantly and deterministically. Defaults: 4 attempts, base 0.5 s,
cap 8 s, `Retry-After` up to 30 s.

**HTTP.** `HttpService(service, client, policy)` has one method,
`call(operation, method, path, *, idempotent, ...)`. It classifies each
outcome:

| Outcome | Idempotent call | Changing call |
|---|---|---|
| connection never opened (`ConnectError`, `ConnectTimeout`) | retry | retry |
| 429, 503 | retry | retry |
| read or write timeout, 500, 502, 504 | retry | `OutcomeUnknown` |
| other 4xx | `ConnectorRejected` | `ConnectorRejected` |
| 2xx | return | return |

It logs one line per attempt (service, operation, attempt, status, outcome,
`duration_ms`) and never logs headers, bodies or query strings. An AST test
fails if any module other than `connectors/http.py` calls a request method on
an HTTP client.

**ServiceNow.** `POST /api/now/table/{table}` with `short_description`,
`description`, `urgency`, `impact` and `correlation_id` (the idempotency
key); `GET /api/now/table/{table}/{sys_id}` for status;
`GET /api/now/table/{table}?sysparm_query=correlation_id={key}` to look a key
up. Incident states map to `TicketStatus` (1 new, 2 in progress, 3 on hold,
6 resolved, 7 closed, 8 cancelled; anything else `unknown`). The table is
`COUNTERSIGN_SERVICENOW_TABLE`, default `incident`, since every instance has
it. `create_ticket` looks the key up first, then creates; on `OutcomeUnknown`
it looks up again, returns what it finds, and creates again only if nothing
is there.

**Graph.** Token from
`POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token` with the
client-credentials grant and scope `https://graph.microsoft.com/.default`,
cached until 60 s before expiry. Messages from
`GET /v1.0/users/{mailbox}/mailFolders/inbox/messages` with
`$filter=receivedDateTime ge {since}`, `$orderby=receivedDateTime asc`,
`$select` and `Prefer: outlook.body-content-type="text"`, following
`@odata.nextLink`. Sending is `POST /v1.0/users/{mailbox}/sendMail`, which
answers 202 with no body. A message's key is its `internetMessageId`, which
stays the same if the message is moved, unlike Graph's `id`.

**Emulators.** `tests/fakes/` holds `FakeServiceNow` and `FakeGraph`: small
stateful handlers for `MockTransport` that implement just the endpoints
above, check the auth header and body shape, and can be told to fail the next
*n* calls in a chosen way (status, timeout, connection refused, act and then
time out). The contract tests run against the mocks and against the live
connectors wired to these.

**Registry.** `build_connectors(settings, *, transport=None, sleep=...)`
returns `Connectors(mailbox, tickets)`. Per service: no variables set, mock;
all set, live; some set, `ConfigurationError` listing the missing names.
`transport` exists for tests and is never set in production code.

New credential variables: `SERVICENOW_INSTANCE_URL`, `SERVICENOW_USERNAME`,
`SERVICENOW_PASSWORD`, `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`,
`GRAPH_CLIENT_SECRET`, `GRAPH_MAILBOX`.

**Logging.** `configure_logging(level, *, json=True, stream=None)` installs
one handler on the `countersign` logger. The formatter emits `ts`, `level`,
`logger`, `event` and any `extra` fields, replacing the value of any field
whose name contains `password`, `secret`, `token`, `authorization` or
`api_key` with `[redacted]`. `authenticate` logs a failure with the key
prefix when one parses; `FallbackExtractor` logs the fallback reason.

**Polling.** `operations.poll_inbox(conn, principal, mailbox)` requires
`request.ingest`. It reads the latest `received_at` already stored, fetches
from that time (inclusive, so the boundary message comes back and is
deduplicated), and ingests each message. It returns `PollResult(new,
repeats, rejected)`. A message the connector could not map arrives as a
`RejectedMessage(id, reason)`, is logged at error level and counted; the rest
of the batch continues.

## Decisions

- **`httpx2`, already installed.** The Anthropic SDK depends on it, it keeps
  the `httpx` API, and its `MockTransport` lets tests drive the real
  connector code. One HTTP library rather than two; pinned explicitly because
  the code now imports it.
- **Retry by idempotency, not by status alone.** A 504 on a read is safe to
  repeat; a 504 on `sendMail` may already have sent the mail. ADR-0011.
- **Idempotency key on tickets, none on mail.** ServiceNow has a field to
  search; Graph `sendMail` has no lookup, so an unknown outcome there goes
  back to a person instead of risking a second email to a vendor.
- **Emulators over recorded responses.** Recordings would need a live
  account to make. Emulators written from the documentation are honest about
  their source and can model failures a recording cannot.
- **A half-configured service is an error.** Silently using the mock would
  let someone believe tickets are being opened when they are not.

## Alternatives considered

| Option | Why not |
|---|---|
| `requests` or `urllib` | No transport hook for tests; a second HTTP stack beside the SDK's |
| A retry library (`tenacity`, `backoff`) | The policy is twenty lines; the idempotency rule is the point, and it would live outside the library anyway |
| Retry every 5xx | Sends duplicate mail and tickets after an ambiguous failure |
| IMAP and SMTP for mail | Not REST, so no JD-Q2 evidence; enterprise mail is Exchange Online behind Graph |
| Jira for tickets | A fine second backend later; ServiceNow is the service-management tool the posting's setting implies |
| Live tests against free developer instances | Needs an account and credentials in CI, against ADR-0006; a ServiceNow developer instance is free, so a manual check is a possible later step |

## Risks and open questions

- **Emulators can share our misreading of the API.** They are written from
  the same documentation as the connectors, so a misunderstanding would pass
  both. The README says the live connectors are untested live.
- **Clock skew on polling.** Fetching from the latest stored `received_at`
  assumes the mailbox and our database agree on time. Fetching inclusively
  and deduplicating on ingest covers equal timestamps, not skew; noted as a
  gap.
- **A rejected message is not fetched again** once a later message is
  stored. It is logged and counted so a person can act; recorded as a gap.

## Verification

| Requirement | How it is shown |
|---|---|
| M5-REQ-01 | contract tests parametrised over mock and live-with-emulator |
| M5-REQ-02 | `test_registry_uses_mocks_without_credentials`, live and partial-configuration tests |
| M5-REQ-03 | retry unit tests with injected sleep; `test_send_is_not_repeated_after_an_ambiguous_failure`; `test_ticket_is_not_duplicated_after_an_unknown_outcome`; single-send-point AST test |
| M5-REQ-04 | error tests per failure kind; malformed-response tests |
| M5-REQ-05 | formatter and redaction tests; `test_no_credential_reaches_the_log` across a failing live run; auth-failure and fallback log tests |
| M5-REQ-06 | emulator request-shape assertions; pagination and token-cache tests |
| M5-REQ-07 | `test_polling_twice_ingests_each_message_once`, rejected-message test, operation matrix |
