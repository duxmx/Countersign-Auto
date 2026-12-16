# M13: Single sign-on for people - Results

Written after the work, before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M13-REQ-01a all three settings turn single sign-on on | yes | `test_all_three_settings_turn_single_sign_on_on`, `test_web_with_single_sign_on_points_people_at_localhost` |
| M13-REQ-01b none set means key sign-in, said to be the demo mode | yes | `test_no_settings_means_key_sign_in`, `test_without_single_sign_on_the_key_page_says_it_is_the_demo_mode`, `test_web_says_which_way_people_sign_in` |
| M13-REQ-01c some set: `web` refuses to start | yes | `test_some_settings_are_refused_naming_what_is_missing`, `test_web_refuses_single_sign_on_half_set_up` |
| M13-REQ-01d one tenant, or `consumers`; `common` and `organizations` refused | yes | `test_only_one_tenant_is_accepted`, `test_consumers_means_microsofts_personal_account_tenant` |
| M13-REQ-01e the secret never printed or logged | yes | `test_the_client_secret_never_prints`, `test_no_secret_code_or_token_reaches_the_log` |
| M13-REQ-02a only Microsoft offered; PKCE, state, nonce | yes | `test_the_sign_in_page_offers_only_microsoft`, `test_the_sign_in_url_carries_pkce_state_and_nonce`, `test_the_code_challenge_is_rfc_7636s_example` |
| M13-REQ-02b the attempt's secrets held server-side | yes | `test_an_attempts_secrets_stay_on_the_server`, `test_an_attempt_expires`, `test_an_attempt_comes_back_once` |
| M13-REQ-02c a wrong state starts nothing | yes | `test_a_wrong_state_spends_the_attempt`, `test_no_token_or_an_unknown_one_finds_no_attempt` |
| M13-REQ-02d Microsoft's errors handled | yes | `test_the_wrong_client_secret_is_refused`, `test_microsoft_unreachable_fails_cleanly`, `test_an_answer_without_an_id_token_fails_cleanly` |
| M13-REQ-02e key sign-in refused under single sign-on | yes | `test_no_key_opens_the_dashboard_under_single_sign_on` |
| M13-REQ-03a to 03c every ID token check | yes | `test_a_token_failing_one_check_is_refused` (one token per check), `test_an_unsigned_token_is_refused`, `test_a_token_signed_by_another_key_is_refused`; a mutation removing the tenant check failed a test |
| M13-REQ-03d a failed check starts nothing, logs which | yes | `test_a_token_that_fails_a_check_starts_nothing_and_logs_which` |
| M13-REQ-03e key rotation: one refetch | yes | `test_a_rotated_key_is_fetched_once`, `test_a_key_microsoft_never_published_is_refused_after_one_fetch` |
| M13-REQ-04a identity is tenant and object ID | yes | `test_an_account_is_found_by_tenant_and_object_id`, `test_the_user_name_never_finds_an_account` |
| M13-REQ-04b signing in grants nothing | yes | `test_an_ended_link_or_deactivated_principal_starts_no_session`, `test_a_deactivated_principal_cannot_be_linked` |
| M13-REQ-04c roles stay in Countersign | yes | `test_the_role_comes_from_countersign_not_the_token` |
| M13-REQ-04d one live link each way | yes | `test_the_database_holds_one_live_link_each_way` |
| M13-REQ-04e agents cannot be linked | yes | `test_an_agent_cannot_be_linked`, `test_enrol_refuses_an_agent_or_an_unknown_name` |
| M13-REQ-05a `principals enrol` | yes | `test_enrol_prints_a_code_that_links_once`, `test_enrol_again_cancels_the_last_code`, `test_enrol_needs_an_administrator` |
| M13-REQ-05b the enrolment form after an unlinked sign-in | yes | `test_the_right_code_links_the_account_once`, `test_a_code_is_read_however_it_is_typed` |
| M13-REQ-05c one refusal message, five tries | yes | `test_every_refusal_says_the_same_thing`, `test_the_fifth_wrong_code_ends_the_attempt` |
| M13-REQ-05d `principals unlink` | yes | `test_list_shows_the_link_and_unlink_removes_it`, `test_unlinking_frees_both_sides_and_is_audited` |
| M13-REQ-05e audited | yes | `test_issuing_and_using_a_code_are_audited` |
| M13-REQ-06a sessions bound to a link, ended with it | yes | `test_unlinking_ends_the_session_at_once`, `test_deactivating_ends_a_linked_session_at_once`, `test_the_upgrade_keeps_every_key_session_and_its_id` |
| M13-REQ-06b cookie flags and CSRF unchanged | yes | `test_a_linked_account_gets_a_session_through_a_continue_page`, `test_forms_still_need_the_sessions_csrf_token` |
| M13-REQ-06c how a session started is audited | yes | `test_a_link_starts_a_session_for_its_principal`, `test_a_key_session_says_so_in_the_audit_log` |
| M13-REQ-07a software keeps its keys | yes | `test_software_keeps_its_keys_under_single_sign_on`; only the dashboard reads the sign-in settings |
| M13-REQ-07b calls to Microsoft through the retry helper | yes | `test_discovery_and_keys_are_retried_and_cached`, `test_redeeming_a_code_is_not_repeated_after_sending` |
| M13-REQ-08a a fake Microsoft signing real RS256 tokens | yes | `tests/fakes/oidc.py` |
| M13-REQ-08b a live check written up | yes, with a gap | `docs/sso-live-run.md`: sign-in and enrolment through Microsoft itself, with a personal account. No approval was made under that session (below) |
| M13-REQ-08c ADR-0020 and the docs | yes | ADR-0020; the Status lines of ADR-0010 and ADR-0015; deployment guide, user guide, architecture, README, traceability |

The suite went from 1265 to 1432 tests.

## Where the plan changed, and why

- **A browser check against the fake.** The plan left real-browser
  behaviour to the live check, because the test client applies cookie
  paths but not SameSite rules. I added `scripts/sso_browser_check.py`,
  which drives Edge through the whole flow against the fake Microsoft,
  so the Lax attempt cookie and the Strict session cookie after the
  continue page are shown in a real browser and can be rerun. Its first
  version reached the real Microsoft with made-up IDs, because Playwright
  cannot intercept a navigation that arrives by redirect; it now follows
  the redirect in two steps.
- **The live check stopped before an approval.** T06 planned a run
  through enrolment to an approval. The run went through sign-in,
  enrolment and the dashboard's pages, then the client secret was
  deleted, because most of it had appeared in a screenshot during setup.
  Deciding is the same code whichever way a session started, and is
  tested under a Microsoft session against the fake
  (`test_forms_still_need_the_sessions_csrf_token`). A second sign-in
  through the continue page was not run live either; the browser check
  covers it against the fake.
- **Where the tests live.** The design put configuration tests in
  `tests/test_config.py` and session tests in `tests/test_auth_sessions.py`.
  They are in `tests/test_oidc.py` and `tests/test_identities.py`, next to
  the code they cover.
- **Two guards shaped the migration.** The version-check guard reads
  every `UPDATE` in `src`, so the sequence counter is carried over with a
  delete and an insert, and every update in `auth/identities.py` is
  written out in full rather than built from pieces.
- **Signing in with a key no longer clears a Microsoft attempt.** Found
  by a test: the attempt cookie is deleted only after a Microsoft sign-in.

## What was learned

- Personal Microsoft accounts carry `oid` and a fixed `tid`, and
  Microsoft accepts a `localhost` Web redirect with a client secret: the
  design's two open questions, answered by the live run.
- A fake written from the same documentation as the code agreed with
  Microsoft on every check the run reached. The run is still the only
  evidence of that.
- The log test I first cited covered the connectors only. Sign-in has its
  own now (`test_no_secret_code_or_token_reaches_the_log`).

## Known gaps carried forward

- Not run against a company's tenant: Conditional Access, MFA required by
  policy and administrator consent have not taken part.
- No approval and no second sign-in through Microsoft itself.
- A disabled leaver keeps a session for up to eight hours unless
  unlinked (ADR-0020).
- Key expiry is M14. The CLI and the REST API still use keys only, by
  design.
