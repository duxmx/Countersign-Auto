# ADR-0015: Dashboard sessions are server-side and bound to a key

- **Status:** Superseded in part by ADR-0020 (a session is bound to a key or a link)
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

- M8: migration `0006_web_sessions.sql` (the token hash is unique; a
  trigger lets a session only be ended, once) and `auth/sessions.py`.
- Data layer: `test_only_the_tokens_hash_is_stored`,
  `test_a_revoked_key_ends_its_sessions_at_once`,
  `test_a_deactivated_principal_loses_its_sessions_at_once`,
  `test_a_session_expires`, `test_signing_out_ends_the_session_once`,
  `test_signing_in_and_out_are_audited`,
  `test_the_database_lets_a_session_only_end` (`tests/test_auth_sessions.py`).
- Through the dashboard: `test_the_cookie_is_a_token_not_the_key_and_is_locked_down`,
  `test_revoking_the_key_ends_the_session_on_the_next_page`,
  `test_signing_out_ends_the_session_even_for_a_copied_cookie`,
  `test_a_post_without_the_sessions_csrf_token_changes_nothing`,
  `test_another_sessions_csrf_token_is_refused` and
  `test_a_post_from_another_site_is_refused_even_with_the_token`
  (`tests/test_web_app.py`).
- M14: a session opened with a key also ends when the key expires
  (ADR-0022, `test_a_session_ends_when_its_key_expires`).
- Every POST, sign-in included, must come from the dashboard's own origin
  when the browser says where it came from
  (`test_a_sign_in_from_another_site_is_refused`).
- `countersign web` answers only to `localhost` and `127.0.0.1` on its own
  port, so a page elsewhere cannot reach it under a name of its own
  (`test_web_answers_only_to_its_own_names`), and a dashboard form over
  64 KiB is refused before it is parsed
  (`test_a_form_too_large_to_be_ours_is_refused_before_it_is_read`,
  `test_a_form_that_hides_its_size_is_refused_once_it_passes_the_limit`).

## Known gaps

- The cookie is not marked `Secure`, because the dashboard is served over
  plain HTTP. `python -m countersign web` binds 127.0.0.1 only and has no
  option to bind elsewhere (`test_web_takes_a_port_but_not_a_host`);
  serving it to other machines needs HTTPS first.
- A request with no `Origin` header passes the origin check. Browsers send
  one on every form post, so this admits scripts and test clients, not a
  page on another site; the CSRF token still applies to them.
- Expiry is tested in the data layer with an injected clock, not through
  the dashboard.
- Ended and expired sessions stay in the table. Nothing prunes them yet.
- People sign in by pasting an API key. Single sign-on is later work.
