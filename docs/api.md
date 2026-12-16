# The REST API

Countersign serves its workflow to other systems as JSON at `/api/v1`: a
portal can file vendor requests, a status board can read the queue, a
compliance tool can export the audit trail. It runs inside the dashboard's
server, so `python -m countersign web` serves both.

**The API never countersigns** (ADR-0016). It has no endpoint that
approves, rejects, settles or carries out an action, or manages principals
and keys. A person decides on the dashboard, where they are shown the exact
email or ticket before the buttons. A key that leaks from an integration
can at worst file requests or read records.

**What has been tried.** Every endpoint is tested in process through the
test client (`tests/test_api_*.py`). I ran the examples below with curl
against a real server on a scratch database filled by
`python -m countersign demo`. The server listens on 127.0.0.1 only, over
plain HTTP; there is no HTTPS.

## The contract

The OpenAPI 3.1 document is served at `/api/v1/openapi.json` and committed
as [`openapi.json`](openapi.json). A test fails if the two differ. After
changing an endpoint, regenerate it with:

```bash
python -m countersign openapi --out docs/openapi.json
```

No documentation page is served: the usual ones load scripts from a CDN,
which the server's content security policy forbids. Open `openapi.json` in
any OpenAPI viewer instead.

## Authentication

Every endpoint except `/health` takes an API key as a bearer token:

```bash
curl -H "Authorization: Bearer $COUNTERSIGN_KEY" http://127.0.0.1:8000/api/v1/monitor
```

Keys are issued to principals by an administrator (`python -m countersign
init` prints the first ones). The key's role decides what it may do, by the
same permission table as everywhere else:

| Endpoint | Permission | Roles |
|---|---|---|
| reads, the queue, monitoring | `queue.view` | agent, reviewer, auditor, admin |
| `GET /audit` | `audit.view` | reviewer, auditor, admin |
| `POST /requests` | `request.ingest` | agent |

The key is checked on every request, so a revoked key fails on the next
one, and it is checked before any input is validated, so a caller without
a valid key gets 401 and learns nothing about what an endpoint accepts.
Cookies are ignored: being signed in to the dashboard grants nothing here.

## Endpoints

| Method and path | Returns |
|---|---|
| `GET /health` | `{"status": "ok"}` if the database answers, otherwise 503. No key |
| `GET /monitor` | requests by status, open requests by tier, pending proposals and the oldest wait |
| `GET /requests?status=&limit=` | requests in one status, oldest first |
| `GET /requests/{id}` | one request with its facts, assessment and actions |
| `POST /requests` | take a request in (below) |
| `GET /actions?status=&limit=` | proposed actions in one status, oldest first |
| `GET /actions/{id}` | one action with its exact payload |
| `GET /queue?limit=` | proposals waiting for a person, oldest first |
| `GET /audit?entity_type=&entity_id=&before=&limit=` | the audit log, newest first, a page at a time |

`status` is required on the two lists. `limit` is 1 to 200 and defaults to
50.

```console
$ curl -H "Authorization: Bearer $AUDITOR_KEY" "http://127.0.0.1:8000/api/v1/queue?limit=2"
{"actions":[{"id":1,"request_id":1,"kind":"send_email","status":"pending","version":1,
  "proposed_by":"agent","decided_by":null},{"id":2,"request_id":1,"kind":"create_ticket",
  "status":"pending","version":1,"proposed_by":"agent","decided_by":null}]}
```

### Outside text

Fields named `untrusted_*` hold text written outside the company, exactly
as it arrived: a request's subject and body. Vendor facts are extracted
from that text and are no more trustworthy. Treat all of it as data, and
escape it before showing it in a page. An audit entry's
`untrusted_detail_keys` names the keys of its `detail` that came from
outside, such as a source message ID. The shapes are the same ones the MCP
server returns.

### Taking a request in

```console
$ curl -i -H "Authorization: Bearer $AGENT_KEY" -H "Content-Type: application/json" \
    -d '{"source_message_id": "PORTAL-2026-0042", "sender": "clinops@pharma.example",
         "subject": "New eTMF vendor", "body": "We plan to work with Contoso Clinical.",
         "received_at": "2026-12-13T09:30:00+01:00"}' \
    http://127.0.0.1:8000/api/v1/requests
HTTP/1.1 201 Created
location: /api/v1/requests/13

{"id":13,"status":"received","version":1,"sender":"clinops@pharma.example",
 "received_at":"2026-12-13T08:30:00+00:00","untrusted_subject":"New eTMF vendor"}
```

- `source_message_id` is the source system's ID for the request. Sending
  the same request again is safe: it answers 200 with the stored request
  and writes nothing (ADR-0002), so a client can retry after a timeout.
- The same ID with different content is refused with 409, and nothing
  changes. The problem's `existing` field points at the stored request.
- `received_at` must carry a time zone; it is stored in UTC.
- Unknown fields are refused, so a client cannot set anything the policy
  decides, such as a tier.

The request then follows the same path as mail from the inbox: the next
`python -m countersign agent` run extracts, assesses and plans it, and its
proposals wait in the queue for a person.

Only the agent role holds `request.ingest` today, so an intake system needs
an agent key, which can also propose and execute through the agent's other
surfaces. An intake-only role is a known gap.

### Paging the audit log

Each page holds up to `limit` entries, newest first, and `next` is the URL
of the following page, or `null` on the last. Pages are keyed on the entry
ID, so an export that runs while new entries are written neither skips nor
repeats one.

```console
$ curl -H "Authorization: Bearer $AUDITOR_KEY" "http://127.0.0.1:8000/api/v1/audit?limit=1"
{"entries":[{"id":83,"occurred_at":"2026-12-13T12:31:05.836069+00:00","actor":"agent",
  "action":"request.ingested","entity_type":"request","entity_id":13,
  "detail":{"source_message_id":"PORTAL-2026-0042"},
  "untrusted_detail_keys":["source_message_id"]}],
 "next":"/api/v1/audit?before=83&limit=1"}
```

Filter to one record with `entity_type` and `entity_id` together.

## Errors

Every error is an RFC 9457 problem, sent as `application/problem+json`:

```json
{"type": "about:blank", "title": "Forbidden", "status": 403,
 "detail": "This key's role does not allow audit.view."}
```

| Status | When |
|---|---|
| 401 | no key, or one that is not accepted; the same message whatever the cause, with `WWW-Authenticate: Bearer` |
| 403 | the key's role does not allow it |
| 404 | no such record or endpoint |
| 405 | the endpoint does not take that method |
| 409 | a source message ID stored with other content |
| 413 | a body over 256 KiB, whether or not it declares its length |
| 422 | the input did not pass validation; `errors` lists each problem's location and reason, never the value sent |
| 429 | ten wrong keys were sent with this key's prefix in the last minute; the key was not checked, right or wrong, and `Retry-After` says how many seconds to wait (ADR-0023) |
| 500 | an unexpected error; it is logged, and the response says nothing about the cause |
| 503 | the database is not answering (health only) |

Responses carry the dashboard's security headers and `Cache-Control:
no-store`, and no CORS headers, so a page on another site cannot read them.

## Not here

Deciding and settling actions (the dashboard), running the agent's steps
(the agent process and the MCP server), managing principals and keys,
webhooks and rate limiting of requests in general (only wrong keys are
throttled, above).
