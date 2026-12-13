# M8: Dashboard - Results

Written 2026-12-12, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M8-REQ-01 Sign in with a key, held in a server-side session | yes | ADR-0015; `auth/sessions.py`, migration 0006; `tests/test_auth_sessions.py`; through the dashboard, `test_the_cookie_is_a_token_not_the_key_and_is_locked_down`, `test_revoking_the_key_ends_the_session_on_the_next_page`, `test_signing_out_ends_the_session_even_for_a_copied_cookie`, `test_a_bad_key_is_refused_with_one_plain_message`, `test_another_sessions_csrf_token_is_refused` |
| M8-REQ-02 The approval queue | yes | `test_the_queue_lists_pending_proposals_oldest_first`, `test_each_queue_row_shows_vendor_kind_tier_and_age`, `test_unknown_outcomes_are_listed_apart_from_pending_ones` |
| M8-REQ-03 The decision screen | yes | `test_the_screen_shows_everything_before_the_controls`, `test_an_email_cannot_inject_markup`, `test_a_stale_decision_is_refused_and_changes_nothing`, `test_a_decision_at_a_version_the_action_is_not_at_is_refused`, `test_a_reviewer_cannot_decide_their_own_proposal`, `test_a_role_that_cannot_decide_sees_no_controls_and_cannot_forge_one`, `test_settling_records_what_the_reviewer_found` |
| M8-REQ-04 Request monitoring | yes | `view_monitor`, `test_the_counts_match_the_database`, `test_the_request_page_shows_its_own_history_only` |
| M8-REQ-05 The audit trail | yes | `view_recent_audit`, `test_the_audit_trail_lists_newest_first`, `test_the_trail_pages_without_gaps_or_repeats`, `test_a_role_without_audit_view_is_refused`, `test_each_page_walks_an_index_without_sorting` |
| M8-REQ-06 Running it and demo data | yes | `python -m countersign web` and `demo`; `test_web_serves_the_dashboard_on_loopback_only`, `test_demo_leaves_the_twelve_samples_waiting_for_review`, `test_demo_calls_no_model_even_with_a_key_set`, `test_a_queue_of_samples_says_so_once` |
| M8-REQ-07 A safe page | yes | `web/security.py`; `test_every_response_carries_the_security_headers`, `test_an_unexpected_error_is_a_plain_page_with_the_headers`, `test_the_dashboard_ships_no_script`, `test_no_template_or_stylesheet_names_another_host`, `test_the_fonts_are_served_by_the_app_with_their_licences` |

Suite: 832 passed (640 before M8), none skipped, run with warnings treated
as errors, with plain `pytest` as CI runs it. `ruff check` and
`ruff format --check` pass.

Deliberately breaking the code confirmed that the key tests can fail:
accepting any CSRF token, skipping the origin check, dropping `HttpOnly`,
turning autoescaping off, removing the headers middleware, loosening the
policy, showing decision controls to every role or on one's own
proposal, and deciding at the current version instead of the one shown
each failed at least one test. The last mutation first passed: a pending
action is always at version 1, so the status check alone refused stale
decisions, and a test now posts a version the action is not at.

An end-to-end run on a scratch database went through the real commands
and a real server: `init`, `demo`, `web`, then sign in, approve, a
cross-site post refused, sign out, and `agent --once` carrying out the
approvals through the mocks.

## Where the plan changed, and why

- **The session data layer is in `auth/`, not `web/`.** It is
  authentication, and the MCP server or the REST API could use it.
- **Every POST checks its origin, sign-in included.** Not in the plan. The
  CSRF token needs a session, so the sign-in form had none; a form post
  from another site is now refused everywhere.
- **New operations and queries:** a pending-proposal count for the rail
  and a newest-first audit read in keyset pages, both index-only, each
  with a query-plan test.
- **Request references are built from the ID alone** (`VR-0001`). The
  first version included the year, which the audit trail, holding only
  the ID, could not print.
- **`web` has no host option.** The cookie cannot be `Secure` without
  HTTPS, so the dashboard binds 127.0.0.1 only.
- **`demo` always uses rules and mocks,** whatever keys are set, so a demo
  never spends money or sends mail. `init --with-demo-principals` now also
  creates an auditor, to show the read-only view.
- **A design review after the build changed eight things,** in a commit
  of its own: a narrow-screen layout bug that made two pages scroll
  sideways, input edges below the 3:1 contrast floor, a missing fact that
  looked neutral, reference numbers losing their face, outside text in
  audit details not marked, a synthetic chip on every row, and an audit
  filter that took 12 but printed VR-0012. It also found that the drafted
  email and ticket described signals differently from the screen (raw
  values like `vendor_cloud`, "Countersign request 1", "question(s)"), so
  the wording moved to shared modules used by both. That changes M6's
  drafted text; the stored assessments are unchanged.
- **A missing fact is not drawn in eosin,** unlike the first sketch:
  eosin is kept for text from outside the company, and a missing fact is
  not that.

## What was learned

- Starlette's template response takes `request` and the status code as
  arguments, so a page passing context named `request` or `status` fails
  or, worse, sets the HTTP status from a domain value. Two pages hit it.
- A CSS grid track sized `auto` will not shrink below a table's width,
  even with the table set to scroll; only `minmax(0, 1fr)` lets it.
- The content security policy shaped the markup: with no inline styles
  allowed, a bar's length had to be an SVG attribute.

## Known gaps carried forward

- **No browser runs in CI.** Layout and narrow screens were checked by
  rendering every page at 1440 and 390 pixels wide and reading the
  captures; contrast is checked by a test over the palette, not by an
  accessibility audit of rendered pages.
- **No HTTPS;** the cookie is not `Secure`, and the dashboard serves
  loopback only (ADR-0015).
- Session expiry is tested in the data layer, not through the dashboard.
  Ended and expired sessions are never pruned.
- People sign in by pasting an API key; single sign-on is later work.
- The mocks keep nothing between runs, so after `demo` a later `agent`
  run cannot find a ticket an earlier one filed and reports a problem.
- On a phone, the queue's wider columns scroll inside the table.
- Unchanged: the live connectors have not met a live system, the Claude
  extractor is tested with a stubbed client only, and no live model has
  driven the MCP server.
