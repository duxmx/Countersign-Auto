# ADR-0016: The REST API takes requests in and reports, and never countersigns

- **Status:** Accepted
- **Date:** 2026-12-13
- **Traces to:** JD-Q2, JD-P3, JD-S3, JD-R5

## Context

M9 serves Countersign over HTTP for other systems: a portal that files
vendor requests, a board that shows the queue, a compliance tool that
exports the audit trail. Those are programs, not people reading a screen.

The dashboard's decision screen exists so that a person sees the request,
the facts, the signals and the exact payload before approving it
(M8-REQ-03a). An HTTP endpoint that approves would ask for none of that. A
script holding a reviewer's key could approve every pending proposal
unread, and a model given an HTTP tool and that key could do what ADR-0013
keeps it from doing through MCP. The posting puts approval "through a
central dashboard" (JD-S3).

The dashboard's forms are plain HTTP too, so a determined key holder could
script them. The difference is what the design invites: the dashboard
makes reading the payload the way to the button, while an API decision
endpoint would make skipping it the easy path.

## Decision

- The REST API reads the workflow (requests, actions, the queue,
  monitoring, the audit log) and takes requests in. It has no endpoint
  that decides, settles, executes, or manages principals or keys.
  Countersigning happens on the dashboard only.
- It is a FastAPI application mounted at `/api/v1` in the dashboard's
  server. FastAPI validates input with pydantic and generates the OpenAPI
  document from the same models.
- A key in `Authorization: Bearer` is checked on every request. Cookies
  are ignored, so a dashboard session grants nothing here.

## Consequences

A key leaked from an integration can at worst file requests or read
records; it cannot move an action. Approving from another tool, say a chat
client, would need a new ADR that supersedes this one and a design showing
the reviewer the payload there. The API is one more framework to know, but
FastAPI sits on the same Starlette the dashboard uses.

## Enforced by

- Planned in M9: a test that compares every route and method the API
  serves with the planned set, and one that posts a decision to the API
  and finds the action still pending.

## Known gaps

- Nothing stops a reviewer scripting the dashboard's forms with their own
  key. The audit trail names them for every decision; that is
  accountability, not prevention.
