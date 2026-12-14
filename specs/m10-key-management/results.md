# M10: Principal and key management - Results

Written 2026-12-14, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M10-REQ-01 Administrator authentication | yes | `__main__.py` (`_admin`), `config.py`; `test_no_admin_key_exits_2_and_says_which_variable`, `test_a_key_that_does_not_authenticate_exits_2_with_one_message`, `test_a_key_without_principal_manage_exits_2` (agent, reviewer, auditor), `test_the_admin_key_is_a_secret_like_the_others`, `test_the_admin_key_never_reaches_the_output` |
| M10-REQ-02 Listing | yes | `test_list_shows_every_principal_and_key_by_prefix`, `test_list_never_shows_a_hash_or_a_key`, `test_list_shows_revocation_and_deactivation`, `test_the_listing_has_every_principal_with_every_key`, `test_the_listing_shows_prefixes_and_never_a_hash` |
| M10-REQ-03 Adding and deactivating | yes | `test_add_prints_a_working_key_once`, `test_add_refuses_an_invalid_name_and_creates_nothing`, `test_add_refuses_a_name_in_use`, `test_a_name_that_could_pass_for_another_is_refused` (ten names), `test_bootstrap_applies_the_name_rule`, `test_deactivate_stops_every_key_of_that_principal` |
| M10-REQ-04 Keys | yes | `test_issue_adds_a_key_and_keeps_the_old_one`, `test_issue_refuses_a_deactivated_principal`, `test_revoke_stops_the_key_at_its_next_use`, `test_rotating_your_own_key_end_to_end`, audit actor checked in both |
| M10-REQ-05 No lockout | yes | ADR-0017; `test_key_management.py`: self-deactivation and own-last-key refused, rotation allowed, a handover between administrators allowed, five attempted lockout sequences by two administrators each acting through its own key, and a refusal writing nothing |
| M10-REQ-06 Errors | yes | exit codes asserted in every command test; `test_a_whole_key_given_as_a_prefix_is_refused_and_not_echoed`, `test_a_newer_database_is_an_error_line_not_a_traceback` (`principals`, `agent`, `web`, `init`), `test_init_with_an_invalid_admin_name_is_an_error_line` |
| M10-REQ-07 Documentation | yes | `docs/deployment.md` (management section, with output from a real run), ADR-0017 and ADR-0010's evidence and gaps, `docs/architecture.md`, `docs/user-guide.md`, README, `docs/traceability.md` JD-R5 |

Suite: 1000 passed (928 before M10), with warnings treated as errors.
`ruff check` and `ruff format --check` pass.

Deliberately breaking the code confirmed the tests can fail. Each of these
failed at least one test: removing the self-deactivation guard, making the
last-key guard never fire, applying the last-key guard to other
principals' keys instead of one's own, dropping the check that refuses a
whole key in place of a prefix, and dropping the newer-database handling.

An end-to-end run on a scratch database used the real commands as
processes: adding a reviewer, issuing a second key, revoking the old one by
prefix, deactivating the auditor, listing, and the refusals (own last key,
deactivating oneself, a whole key as the prefix, a reviewer's key used for
management). The guide's example output comes from that run. The keys
stayed in a file and were never printed.

## Where the plan changed, and why

- **A whole key in place of a prefix.** Not in the plan. While building
  `keys revoke` it became clear that someone would paste a key where the
  prefix goes, and the not-found message would then print the key back to
  the terminal. The argument is now checked against the prefix's form
  before it is used, and refused without being echoed.
- **Already revoked or deactivated.** The plan mapped these to the
  generic conflict error, whose message ("is in a state that does not
  allow this change") does not say what is wrong. The commands check first
  and say "already revoked" or "already deactivated".
- **Adding a principal and its first key share one transaction**, so a
  failure between the two cannot leave a principal with no key.
- **A name starting with `-`** cannot be typed as an argument anyway, as
  `argparse` reads it as an option, so the test uses `.x` for the
  bad-first-character case.

## What was learned

- The lockout guards needed the test to authenticate each step by key.
  Operations take a principal, so a first draft let an administrator whose
  key was already revoked go on acting, which no entry point allows. The
  sequence test now does what every entry point does: authenticate, then
  act.
- The name rule had to live in the data layer, not the operations layer,
  because `init`'s `bootstrap_admin` never passes through operations.

## Known gaps carried forward

- The lockout guards, like every operations-layer rule, do not hold for a
  raw call into the data layer (ADR-0017).
- An administrator can issue a reviewer's key and use it; recorded, not
  prevented (ADR-0010).
- There is still no way to close a request by hand, so a request whose
  ticket was rejected stays in review.
