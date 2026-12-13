# M9: REST API - Design

- **Status:** Shipped (frozen)
- **Implements:** M9-REQ-01 to M9-REQ-07

## Approach

**Stack.** FastAPI, mounted at `/api/v1` inside the dashboard's Starlette
application, so one server and one command serve both. FastAPI is built on
Starlette and validates request bodies and query parameters with pydantic,
which the project already uses at every trust boundary, and it generates
the OpenAPI document from the same models, so the published contract
cannot drift from the code. ADR-0016 records this and the rule that the
API never countersigns.

**Layout.**

```
src/countersign/
  results.py        response shapes shared with the MCP server (moved from mcp/results.py)
  api/
    __init__.py     create_api(settings) -> FastAPI
    app.py          routes, the bearer key, per-request connection
    bodies.py       request bodies (intake)
    problems.py     RFC 9457 problem responses, the body size limit
  web/app.py        + Mount("/api/v1", create_api(settings))
  __main__.py       + openapi (prints the document)
docs/
  api.md            calling each endpoint
  openapi.json      the committed contract
```

**Endpoints.**

| Method and path | Returns | Permission |
|---|---|---|
| `GET /health` | `{"status": "ok"}`, or 503 | none |
| `GET /requests?status=&limit=` | requests in one status, oldest first | `queue.view` |
| `GET /requests/{id}` | the request, facts, assessment, actions | `queue.view` |
| `POST /requests` | 201 and `Location`, or 200 for a repeat | `request.ingest` |
| `GET /actions?status=&limit=` | actions in one status, oldest first | `queue.view` |
| `GET /actions/{id}` | the action with its exact payload | `queue.view` |
| `GET /queue?limit=` | pending proposals, oldest first | `queue.view` |
| `GET /monitor` | the dashboard's counts | `queue.view` |
| `GET /audit?entity_type=&entity_id=&before=&limit=` | a page of entries and the next page's URL | `audit.view` |

`status` is required on the two lists, so a client always says what it is
asking for.

**Authentication.** A FastAPI `HTTPBearer` reads the header and documents
the scheme in the contract. A module-level dependency then checks the key
in a short connection of its own, before any query or body is validated,
so a caller without a valid key gets 401 and never a 422 describing the
input. Each endpoint is a plain function that FastAPI runs on a worker
thread; it opens its own connection there and calls one guarded
operation, which re-reads the principal by ID. No connection passes from
the dependency to the endpoint: FastAPI may run them on different
threads, and a SQLite connection belongs to the thread that opened it.
Cookies are never read. (Planned as one connection opened in each
endpoint; changed while building, see `results.md`.)

**Errors.** One handler per refusal, each a problem response:

| Raised | Status |
|---|---|
| `AuthenticationError`, or no bearer header | 401, `WWW-Authenticate: Bearer` |
| `PermissionDenied` | 403 |
| `NotFoundError`, an unknown route | 404 |
| method not served | 405 |
| repeated source message ID with other content | 409 |
| body over the limit | 413 |
| `RequestValidationError`, bad audit filter | 422, each problem's location and reason only |
| anything else | 500, logged, no detail |

**Body limit.** ASGI middleware on the API counts the bytes it receives and
answers 413 once they pass 256 KiB, so a body without a `Content-Length`
is capped too. A declared length over the limit is refused before reading.

**Intake.** The body is a pydantic model: `source_message_id`, `sender`,
`subject`, `body`, `received_at` (an aware datetime, stored in UTC), each
with a length bound. The endpoint calls `operations.ingest`. When the
result is not new, the endpoint compares the stored sender, subject, body
and time with the submitted ones and answers 409 if any differ.

**Audit paging.** Keyset, as on the dashboard: `before` is the ID of the
last entry seen, and each page's `next` holds the URL of the following page,
or `null` on the last.

**Contract.** `create_api` sets the title, version and
`servers: [{"url": "/api/v1"}]`, and turns off `/docs` and `/redoc`. The
committed `docs/openapi.json` is `python -m countersign openapi`'s output;
a test regenerates it and compares.

## Decisions

- **Mounted, not a second server.** One loopback server, one port, one set
  of security headers. The dashboard checks origin and CSRF tokens in its
  own handlers, so they do not touch the API; the API ignores cookies, so
  the dashboard's session cannot be used against it from another site.
- **Response shapes shared with the MCP server.** `mcp/results.py` moves
  to `countersign/results.py`. A request reads the same, with the same
  `untrusted_*` fields, whichever surface returns it.
- **A repeated ID with other content is a conflict, not a silent repeat.**
  ADR-0002 makes a repeat safe; an ID reused for a different request is a
  client bug, and returning the old request as if it were the new one
  would hide it.
- **No ETags.** With no write to an existing record over HTTP, there is
  nothing for `If-Match` to protect.

## Alternatives considered

| Option | Why not |
|---|---|
| Starlette routes only | Validation and the OpenAPI document by hand: more code, and a contract that can drift from it |
| Decisions over HTTP with `If-Match` | ADR-0016: an approval nobody had to look at |
| A separate API server and port | Two servers to run and secure for one local tool |
| API key in a query parameter | Lands in logs and browser history |
| FastAPI's `/docs` page | Loads scripts from a CDN, which the policy forbids |

## Risks and open questions

- **An intake system needs the agent's role.** Only the agent holds
  `request.ingest`, so a portal posting requests would hold a key that can
  also propose and execute through other surfaces. An intake role needs a
  migration that rebuilds the principals table's CHECK; left for later and
  recorded as a gap.
- **No HTTPS.** As for the dashboard, loopback only.

## Verification

| Requirement | How it is shown |
|---|---|
| M9-REQ-01 | each refusal kind is 401 with the same body; revoke between requests; cookie alone; role by endpoint matrix against the table |
| M9-REQ-02 | lists and detail against a known database; `untrusted_*` fields; limit bounds; 404 |
| M9-REQ-03 | newest first; paging across a write without gaps or repeats; bad filters; reviewer and auditor allowed, agent refused |
| M9-REQ-04 | 201 and `Location`; repeat is 200 with one audit entry; other content is 409 and unchanged; offset time stored in UTC; naive time refused |
| M9-REQ-05 | the served routes and methods equal the planned set; posting a decision is 404 or 405 and the action stays pending |
| M9-REQ-06 | problem shape on every error; 422 without the submitted value; 500 without detail; 413 with and without a length; no CORS headers; security headers |
| M9-REQ-07 | committed contract matches; no docs page; health 200 and 503; `web` mounts the API |
