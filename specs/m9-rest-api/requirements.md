# M9: REST API - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-Q2, JD-P3, JD-R5, JD-R6
- **Related ADRs:** ADR-0001, ADR-0002, ADR-0004, ADR-0010, ADR-0013, ADR-0016 (new)

## Problem

Countersign consumes REST APIs (Microsoft Graph, ServiceNow) but serves
none. The posting asks for "REST APIs, HTTP requests and JSON" (JD-Q2), and
other systems around a vendor onboarding process need a way in that is not
a person at a dashboard: a procurement portal that files requests, a status
board that shows the queue, a compliance tool that exports the audit trail.

What the API must not become is a second, unwatched way to approve. The
dashboard's decision screen shows the request, the facts, the signals and
the exact payload before the controls (M8-REQ-03a). A decision over HTTP
would show nothing, and a script or a model holding a reviewer's key could
approve without anyone reading anything, which ADR-0013 rules out for the
MCP server. So the API takes requests in and reports on the workflow, and
countersigning stays on the dashboard (ADR-0016).

## Requirements

### M9-REQ-01: Authentication and permissions (ADR-0010, ADR-0016)

- **M9-REQ-01a** Every endpoint except the health check requires
  `Authorization: Bearer <key>`. A missing, malformed, unknown or revoked
  key, or an inactive principal, gets 401 with `WWW-Authenticate: Bearer`
  and the same message in every case.
- **M9-REQ-01b** The key is checked again on every request: a key revoked
  between two requests is refused on the second.
- **M9-REQ-01c** Cookies grant nothing: a dashboard session cookie without
  a key gets 401.
- **M9-REQ-01d** A principal whose role lacks an endpoint's permission
  gets 403. The check is the permission table's; a test drives every
  endpoint with every role and compares the result with the table.

### M9-REQ-02: Reading the workflow

- **M9-REQ-02a** Requests in one status, oldest first, and one request
  with its latest facts, assessment and actions.
- **M9-REQ-02b** Actions in one status, the pending queue oldest first,
  and one action with its exact payload.
- **M9-REQ-02c** The monitoring counts the dashboard shows: requests by
  status, open requests by tier, pending proposals and the oldest wait.
- **M9-REQ-02d** Text from outside the company is returned in fields named
  `untrusted_*`, in the same shapes the MCP server returns.
- **M9-REQ-02e** A list takes a `limit` from 1 to 200; a missing record is
  404.

### M9-REQ-03: Audit export

- **M9-REQ-03a** Principals holding `audit.view` read the audit log newest
  first, optionally for one entity, a page at a time. Each page links to
  the next; paging neither skips nor repeats an entry while new entries are
  written.
- **M9-REQ-03b** A filter naming a kind of record that does not exist, or
  an entity ID without its kind, is refused with 422.

### M9-REQ-04: Taking a request in (ADR-0002)

- **M9-REQ-04a** `POST /requests` stores an email-shaped request from
  another system. A new one gets 201 with a `Location` header. A source
  message ID already stored gets 200 and the stored request, and nothing
  new is written or audited.
- **M9-REQ-04b** A repeat of a stored source message ID with different
  content is refused with 409, and nothing changes: a client reusing an ID
  for another request has a bug, and storing either version silently would
  hide it.
- **M9-REQ-04c** The received time must carry a time zone and is stored in
  UTC, as mail from the inbox is.

### M9-REQ-05: No countersigning over HTTP (ADR-0016)

- **M9-REQ-05a** No endpoint decides an action, settles an unknown
  outcome, executes an action, or manages principals or keys. A test lists
  every route and method the API serves and compares them with the planned
  set.

### M9-REQ-06: Errors and limits

- **M9-REQ-06a** Every error response is `application/problem+json`
  (RFC 9457) with `type`, `title`, `status` and `detail`.
- **M9-REQ-06b** A request that fails validation gets 422 with the
  location and reason of each problem, without echoing the submitted
  values back.
- **M9-REQ-06c** An unexpected error is a 500 with no internal detail in
  the response, and is logged.
- **M9-REQ-06d** A request body over 256 KiB is refused with 413 before it
  is parsed, whether or not it declares its length.
- **M9-REQ-06e** No response carries CORS headers, and every response
  carries the dashboard's security headers.

### M9-REQ-07: The contract and running it

- **M9-REQ-07a** The OpenAPI document is served at
  `/api/v1/openapi.json` and committed as `docs/openapi.json`; a test fails
  if the two differ.
- **M9-REQ-07b** No interactive documentation page is served: the usual
  ones load scripts from another host, which the dashboard's policy
  forbids.
- **M9-REQ-07c** `GET /api/v1/health` needs no key and answers 200 when
  the database answers, 503 when it does not, with nothing else in the
  body.
- **M9-REQ-07d** `python -m countersign web` serves the API at `/api/v1`
  beside the dashboard, on 127.0.0.1 only. `docs/api.md` shows how to call
  each endpoint with curl.

## Out of scope

- Deciding, settling or executing actions over HTTP (ADR-0016).
- Running the agent's steps (extract, assess, plan, track) over HTTP: the
  agent process and the MCP server do those.
- Managing principals and keys over HTTP.
- An intake-only role. Today an intake system needs a key whose role holds
  `request.ingest`, which only the agent role does. Recorded as a gap.
- Webhooks, rate limiting, HTTPS, and paging cursors for lists other than
  the audit log (they take a limit only).

## Invariants touched

- **ADR-0001 and ADR-0013.** No endpoint can approve, so no key can
  approve through the API, whoever holds it (M9-REQ-05a).
- **ADR-0002.** Intake goes through the same idempotent insert as the
  inbox, and refuses a repeated ID with different content (M9-REQ-04).
- **ADR-0003.** The API writes only through the existing guarded
  operations, which are version-checked.
- **ADR-0004.** The audit export reads; nothing in the API writes the
  audit log directly.
- **ADR-0006.** Tested in process with the test client, with no network
  and no credentials.
