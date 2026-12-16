# ADR-0020: People sign in with Microsoft; keys are for software

- **Status:** Accepted
- **Date:** 2026-12-15
- **Traces to:** JD-R5, JD-P4
- **Supersedes:** ADR-0010 in part (how people sign in to the dashboard),
  ADR-0015 in part (a session is bound to a key)

## Context

Under ADR-0010 and ADR-0015 a person signs in to the dashboard by pasting
an API key. The people who sign in are the ones who countersign sends to
vendors, so their sign-in matters most, and a key is the weakest way to do
it:

- It is a long-lived secret a person has to keep somewhere: a password
  manager at best, a text file or a chat message at worst.
- Whoever holds it is the reviewer. There is no second factor.
- It does not expire. A leaver keeps access until someone revokes it.
- None of the company's sign-in controls apply: no MFA, no Conditional
  Access, no sign-in log in the identity provider.

A company running Countersign already has an identity provider, usually
Microsoft Entra ID, which does all of this for every other system.

## Decision

1. **Microsoft proves who someone is; Countersign decides what they may
   do.** The dashboard signs people in with OpenID Connect: the
   authorization code flow with PKCE, state and nonce, against one
   Microsoft tenant. The ID token is checked in full (signature with
   RS256 only, issuer, audience, times, nonce, tenant, object ID).
2. **An account is its tenant and object ID.** Never its email address
   or user name, which can change or be given to someone else.
3. **Signing in grants nothing by itself.** An account reaches a principal
   only through a link, made once with a one-time enrolment code that an
   administrator issues for that principal. Roles stay on principals,
   fixed for life (ADR-0010); nothing in the token sets or changes one.
4. **One account, one principal, both ways,** enforced by the database.
   Agents cannot be linked: they are software.
5. **With single sign-on configured, no key opens the dashboard,** for
   any role. Keys stay for software (the agent, the MCP server, the REST
   API) and for the administrator's commands.
6. **Without it, people sign in with a key as before,** and the page says
   this is the demo mode. All three settings or none; a partial setup is
   refused at start (ADR-0006).
7. A session is bound to whichever of a key or a link started it, and
   every request re-checks that one and the principal (ADR-0015 otherwise
   unchanged). Unlinking or deactivating someone stops them on their next
   click.

## Consequences

People get MFA, Conditional Access and the company's sign-in log without
Countersign implementing any of them, and leaving the company ends their
way in at Microsoft. Enrolment is one more step for an administrator per
person, and it is in the audit log.

If Microsoft is down, nobody signs in to the dashboard and approvals wait.
Nothing is sent without a countersignature, so an outage delays work and
does not make it unsafe. There is no break-glass dashboard access.

The dashboard has to be opened at `http://localhost:<port>`, the only
plain-HTTP redirect address Microsoft accepts, and depends on two cookies
with different SameSite rules (see `specs/m13-single-sign-on/design.md`).

## Enforced by

- M13: links, enrolment codes and sign-in attempts in
  `src/countersign/db/migrations/0008_single_sign_on.sql` and
  `src/countersign/auth/identities.py`; the token checks in
  `src/countersign/auth/oidc.py`; the routes in `src/countersign/web/app.py`;
  `principals enrol` and `principals unlink` in `src/countersign/__main__.py`.
- Every token check, each with a token that fails only it:
  `test_a_token_failing_one_check_is_refused`,
  `test_a_token_signed_by_another_key_is_refused`,
  `test_an_unsigned_token_is_refused`,
  `test_hs256_keyed_with_the_public_key_is_refused`,
  `test_a_rotated_key_is_fetched_once` (`tests/test_oidc.py`).
- One tenant only: `test_only_one_tenant_is_accepted`; all or none:
  `test_some_settings_are_refused_naming_what_is_missing`.
- Signing in grants nothing: `test_an_unlinked_account_is_asked_for_a_code_and_gets_nothing_else`,
  `test_another_account_in_the_tenant_gets_nothing`,
  `test_the_role_comes_from_countersign_not_the_token`.
- One account, one principal: `test_the_database_holds_one_live_link_each_way`,
  `test_an_agent_cannot_be_linked` (`tests/test_identities.py`).
- No key opens the dashboard under single sign-on:
  `test_no_key_opens_the_dashboard_under_single_sign_on`; software keeps
  its keys: `test_software_keeps_its_keys_under_single_sign_on`
  (`tests/test_web_sso.py`).
- A forged or replayed return from Microsoft starts nothing:
  `test_a_callback_this_browser_did_not_start_is_refused`,
  `test_a_replayed_callback_starts_nothing`,
  `test_a_wrong_state_spends_the_attempt`.
- Unlinking stops a person at once:
  `test_unlinking_ends_the_session_on_the_next_click`.
- The cookies in a real browser, against the fake Microsoft:
  `scripts/sso_browser_check.py`.
- Against Microsoft itself: run once by hand with a personal account,
  through sign-in and enrolment (`docs/sso-live-run.md`); never against a
  company's tenant.

## Known gaps

- **MFA is the tenant's.** Countersign does not read `amr` or `acr`. A
  tenant without Conditional Access gets no MFA from Countersign, and
  personal Microsoft accounts cannot be held to a company's policies at
  all.
- **Up to eight hours after a leaver is disabled.** There is no
  back-channel logout or SCIM: a person disabled in Microsoft keeps a
  session already started until it expires, unless an administrator
  unlinks or deactivates them in Countersign.
- **The administrator's commands still take a key.** A device code sign-in
  for the command line is a later step.
- **An administrator can still enrol a second account they control as a
  reviewer.** In a company tenant that takes a second work account. It is
  audited, not prevented, as ADR-0010 already accepts.
- **No HTTPS** (ADR-0015): the code Microsoft sends back crosses loopback
  over plain HTTP. PKCE means it is useless without the verifier, which
  never leaves the server.
