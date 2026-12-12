# ADR-0014: Starlette over Streamlit for the approval dashboard

- **Status:** Accepted
- **Date:** 2026-12-12
- **Traces to:** JD-R3, JD-P3, JD-R5

## Context

The posting asks for "a web dashboard (e.g. Streamlit) for request
monitoring, approval queues and audit trails". Streamlit is quick for data
views and familiar to data teams. But this dashboard's core job is a
governed write: a named person approves an exact payload, at the version
they read, and the database records it.

Streamlit reruns the whole script on every interaction and keeps state in
a per-session object. That makes "approve exactly what I am looking at",
"refuse a stale or repeated submit", CSRF protection and explicit HTTP
status codes things to work around rather than things the framework gives.
Its look can be themed but not designed.

## Decision

The dashboard is a Starlette application serving server-rendered HTML.
Each decision is a form that carries the version shown and a CSRF token,
posts to one route, and calls the same guarded operation the agent and the
MCP server use. Monitoring is part of the same app.

## Consequences

Explicit routes, status codes, cookies and headers, testable with
Starlette's test client and no browser. The REST API (M9) can live in the
same application. The cost is writing templates and CSS by hand, and
charts, if wanted later, without Streamlit's one-line helpers. Streamlit
remains a reasonable choice for a read-only analytics view beside this.

## Enforced by

- Planned in M8: the dashboard tests drive every route through
  Starlette's test client.

## Known gaps
