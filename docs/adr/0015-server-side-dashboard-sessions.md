# ADR-0015: Dashboard sessions are server-side and bound to a key

- **Status:** Accepted
- **Date:** 2026-12-12
- **Traces to:** JD-R5, JD-P4

## Context

People sign in to the dashboard with their API key (ADR-0010). The
browser then needs something to hold between requests. Putting the key in a
cookie would make a stolen cookie a stolen key. A signed cookie needs a
signing secret, which either breaks running with zero credentials
(ADR-0006) or is generated per process, and it cannot be revoked by
signing out.

## Decision

- The browser holds a random session token. Only its SHA-256 hash is
  stored, in `web_sessions`, with the key and principal it belongs to, a
  CSRF token, and an expiry eight hours ahead.
- Every request re-checks the session, the key and the principal, so a
  revoked key or deactivated principal is refused at once.
- Signing out ends the session in the database. Signing in and out are
  audited.
- The cookie is HttpOnly and SameSite=Strict; state-changing forms also
  carry the session's CSRF token.

## Consequences

Sessions survive a restart and can be ended from the server. Each request
costs one indexed lookup. Ending every session of a principal is a single
update when that is needed.

## Enforced by

- Planned in M8: sign-in and sign-out tests, a revoked key and an expired
  session refused mid-session, CSRF refusals, and cookie flag checks.

## Known gaps
