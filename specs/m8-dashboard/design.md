# M8: Dashboard - Design

- **Status:** Shipped (frozen)
- **Implements:** M8-REQ-01 to M8-REQ-07

## Approach

**Stack.** Starlette, already installed with the MCP SDK, serving
server-rendered Jinja templates and one hand-written stylesheet. No
JavaScript: every action is an HTML form posting to the server, which
validates, calls the guarded operations layer and redirects. ADR-0014
records why this and not Streamlit.

**Layout.**

```
src/countersign/
  web/
    __init__.py
    app.py          create_app(settings) -> Starlette; routes; error pages
    security.py     security headers middleware, CSRF and origin checks
    templates/      base, sign_in, queue, action, requests, request, audit, error
    static/         countersign.css, fonts/ (self-hosted, with licences)
  auth/sessions.py  sign_in, current_session, sign_out (data layer for 0006)
  demo/
    sample_emails.json   moved from tests/data, shared by tests and `demo`
  db/migrations/0006_web_sessions.sql
  __main__.py       + web, demo
```

**Sessions (ADR-0015).** Table `web_sessions`: `id`, `token_hash` (SHA-256,
unique), `api_key_id`, `principal_id`, `csrf_token`, `created_at`,
`expires_at` (eight hours), `ended_at`, `version`. Sign-in authenticates
the key, inserts a row and sets cookie `cs_session` (HttpOnly,
SameSite=Strict, Path=/). Each request looks the token's hash up, joined to
the key and principal, and refuses it if ended, expired, revoked or
inactive. Sign-out sets `ended_at` with a version check. Both are audited.
The cookie is not `Secure`, because the dashboard is served over plain
HTTP on 127.0.0.1; that is recorded as a gap, with HTTPS out of scope.

**Pages.**

| Route | Page | Permission |
|---|---|---|
| `GET/POST /sign-in`, `POST /sign-out` | sign in with a key | none |
| `GET /` | redirect to the queue | signed in |
| `GET /queue` | pending proposals, then unknown outcomes | `queue.view` |
| `GET /actions/{id}` | the decision screen | `queue.view` |
| `POST /actions/{id}/decision` | approve or reject at a version | `action.decide` |
| `POST /actions/{id}/settlement` | settle an unknown outcome | `action.decide` |
| `GET /requests` | monitoring: counts by status and tier, list by status | `queue.view` |
| `GET /requests/{id}` | request, assessment, actions, its audit history | `queue.view`, history needs `audit.view` |
| `GET /audit` | audit log, newest first, filter by entity | `audit.view` |

A refusal from the operations layer maps to a page: `PermissionDenied` to
403, `NotFoundError` to 404, `ConflictError` to the decision screen again
with the current state and a message, a self-approval to the same with its
own message. Nothing is retried.

**New operations.** `view_monitor` (counts by status; open requests by
tier), guarded by `queue.view`, backed by indexed queries.

**Visual direction.** A pathology case report: a hematoxylin violet rail,
a cool glass-white ground, one ink for system text, an eosin pink stain
used only for text from outside the company, tier colours as state only.
Source Sans 3 throughout and Roboto Mono for accession numbers, both
self-hosted. Evidence sits in hairline-ruled modules; risk signals share
one fixed magnitude ramp; the decision screen is two hard halves, what came
in and what will go out, with the sign-out block last. Recorded in
`DESIGN.md` once built.

## Decisions

- **No JavaScript.** Forms and redirects are enough, keep the CSP strict
  and keep every action a plain HTTP request the tests can drive.
- **Server-side sessions.** See ADR-0015.
- **Origin checked on every POST.** The CSRF token needs a session, so
  the sign-in form has none; a form post's `Origin` header from another
  site is refused everywhere, sign-in included.
- **Synthetic by domain.** `.example` is reserved for examples (RFC 2606),
  so labelling by domain cannot mislabel a real request.
- **Sample data moves to the package.** Production code must not read from
  `tests/`; the tests read the same file from its new home.

## Alternatives considered

| Option | Why not |
|---|---|
| Streamlit | See ADR-0014 |
| Signed cookie sessions | Needs a signing secret (breaks zero-credential runs unless generated per process), and sign-out cannot revoke a cookie |
| Store the API key in the cookie | A stolen cookie would be a stolen key |
| HTMX or a SPA | Adds script, a CSP exception and a second test surface for no task that needs it |

## Risks and open questions

- **No HTTPS locally.** The session cookie travels in clear on loopback.
- **Keys as passwords.** Reviewers paste a long key to sign in; SSO is
  later work.

## Verification

| Requirement | How it is shown |
|---|---|
| M8-REQ-01 | sign-in, sign-out, revoked key mid-session, expired session, CSRF missing or wrong, cookie flags |
| M8-REQ-02 | queue order and sections |
| M8-REQ-03 | decision screen content order; injected markup escaped; stale and self decisions refused; auditor sees no controls and a forged post is 403 |
| M8-REQ-04 | counts against a known database; request page |
| M8-REQ-05 | audit page for auditor; 403 for agent |
| M8-REQ-06 | `demo` leaves 24 pending proposals; `web` builds the app |
| M8-REQ-07 | headers on every response; no external URL in any page |
