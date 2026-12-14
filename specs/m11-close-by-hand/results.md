# M11: Closing a request by hand - Results

Written 2026-12-14, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M11-REQ-01 Who can close | yes | `request.close` held by the reviewer only (`test_only_the_reviewer_role_may_close`); the operation matrix drives `close_request` with every role; the dashboard refuses the auditor, admin and agent (`test_other_roles_see_no_form_and_are_refused`); no REST or MCP route or tool added |
| M11-REQ-02 When a request can be closed | yes | ADR-0018; `test_an_open_proposal_blocks_closing_and_is_named` (pending, approved, executing, unknown), `test_a_request_with_only_finished_proposals_can_be_closed`, `test_only_a_request_in_review_can_be_closed`, `test_the_close_is_version_checked` |
| M11-REQ-03 A reason is recorded | yes | `test_a_reason_is_required`, `test_the_audit_entry_says_who_closed_it_by_hand_and_why`, and the history on the request page (`test_a_reviewer_closes_a_stuck_request_with_a_reason`) |
| M11-REQ-04 Nothing new for a closed request | yes | `test_nothing_can_be_proposed_for_a_closed_request` (data layer), `test_a_follow_up_for_a_closed_request_is_refused` (over MCP) |
| M11-REQ-05 The dashboard | yes | `tests/test_web_close.py`: the form and its result, open proposals listed instead, a hand-made post over them refused, blank and over-long reasons, a stale version, a forged form token |
| M11-REQ-06 Documentation | yes | `docs/user-guide.md`, `docs/architecture.md`, ADR-0018, README, `docs/traceability.md` JD-R3 |

Suite: 1033 passed (1000 before M11), with warnings treated as errors.
`ruff check` and `ruff format --check` pass.

Deliberately breaking the code confirmed the tests can fail. Each of these
failed at least one test: dropping the open-proposal check, dropping the
in-review check, and counting only pending proposals as open.

The close form has been checked through its HTML and the test client, not
looked at in a browser.

## Where the plan changed, and why

- **The proposal guard came first, as a fix.** Planning showed that
  nothing refused a proposal for a closed request, which was already
  reachable for requests closed by their ticket: a model's follow-up email
  could be queued, approved and sent about a closed case. It shipped as its
  own task and commit (`fix(db)`), with regression tests, before the
  feature that made it more likely.
- **A blank reason is a 409 with a message, not a 400.** The plan treated
  a missing reason as a bad request. A reason of only spaces is something a
  person types, so the operation refuses it with a message and the page
  shows it; only a reason over the length cap, which the form itself
  prevents, is a 400.
- **The request page's "changed first" message is its own.** The decision
  screen's message speaks of a proposal; reusing it would have told the
  reviewer the wrong thing changed.

## What was learned

- A new way to end a record's life is a reason to check what else assumed
  it could not end that way. The executor's indifference to request status
  was safe only because requests closed after their work was done.

## Known gaps carried forward

- A closed request cannot be reopened (ADR-0018).
- The form has not been reviewed visually in a browser.
