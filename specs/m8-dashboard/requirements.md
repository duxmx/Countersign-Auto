# M8: Dashboard - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R3, JD-S3, JD-P3, JD-R5
- **Related ADRs:** ADR-0001, ADR-0003, ADR-0004, ADR-0010, ADR-0012, ADR-0014 (new), ADR-0015 (new)

## Problem

Every proposal waits for a person, and today that person has to call the
operations layer from Python. The posting asks for "a web dashboard for
request monitoring, approval queues and audit trails" (JD-R3) through which
"team members approve every proposed action" (JD-S3).

The dashboard is where the countersignature happens, so it carries the
product's principles (`PRODUCT.md`): a reviewer sees everything, including
the exact payload, before approving; text from outside the company is
visibly marked; every tier explains itself; and a stale decision is
refused rather than applied over someone else's.

A local run also has nothing to show: the mock inbox is empty (M6 known
gap). The dashboard needs demo data, clearly labelled as synthetic.

## Requirements

### M8-REQ-01: Sign in with a key, held in a server-side session (ADR-0015)

- **M8-REQ-01a** A person signs in with their API key. The key is never
  stored in a cookie; the browser holds a random session token whose hash
  is stored, like a key's.
- **M8-REQ-01b** Every request re-checks the session, the key and the
  principal: a revoked key, deactivated principal, expired session or
  signed-out session is refused at once.
- **M8-REQ-01c** Signing in and out is audited. A failed sign-in says only
  that the key was not accepted.
- **M8-REQ-01d** Every form that changes state carries a per-session CSRF
  token; the cookie is HttpOnly and SameSite=Strict.

### M8-REQ-02: The approval queue

- **M8-REQ-02a** Pending proposals, oldest first, with vendor, kind, tier
  and age; unknown outcomes waiting to be settled are listed separately.

### M8-REQ-03: The decision screen

- **M8-REQ-03a** One screen shows the request as received, the extracted
  facts with missing ones marked, every risk signal with its points, and
  the exact payload with its recipient, before the Approve and Reject
  controls.
- **M8-REQ-03b** Text from outside the company is visibly distinguished
  from system text, and escaped: an email cannot inject markup.
- **M8-REQ-03c** A decision carries the version shown. A stale or
  self-made decision is refused with a plain message, and nothing changes.
- **M8-REQ-03d** A principal whose role cannot decide sees no decision
  controls, and a forged decision from them is refused by the permission
  table.
- **M8-REQ-03e** An unknown outcome can be settled from the screen: it
  happened, or it did not and may run again (ADR-0012).

### M8-REQ-04: Request monitoring

- **M8-REQ-04a** Counts of requests by status and of open requests by
  tier, and a list of requests by status.
- **M8-REQ-04b** A request page shows the request, its assessment, its
  actions and its audit history.

### M8-REQ-05: The audit trail

- **M8-REQ-05a** Principals holding `audit.view` see the audit log, newest
  first, filterable by entity; others are refused.

### M8-REQ-06: Running it and demo data

- **M8-REQ-06a** `python -m countersign web` serves the dashboard on
  127.0.0.1.
- **M8-REQ-06b** `python -m countersign demo` runs the agent once over the
  twelve synthetic sample emails, through the normal ingest path, leaving
  their proposals pending.
- **M8-REQ-06c** Requests from the reserved `.example` domain are labelled
  synthetic wherever they appear.

### M8-REQ-07: A safe page

- **M8-REQ-07a** Every response carries a content security policy with no
  script source, and headers that refuse framing and content sniffing.
  The dashboard uses no JavaScript.
- **M8-REQ-07b** Fonts are served by the app itself; no page fetches from
  another host.

## Out of scope

- Single sign-on. Keys per principal are the identity until a later
  milestone.
- Managing principals and keys from the dashboard (admin work stays in the
  operations layer).
- HTTPS termination and deployment beyond local (out of scope project-wide).
- The REST API (M9).
