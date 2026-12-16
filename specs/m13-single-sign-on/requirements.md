# M13: Single sign-on for people - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R5, JD-P4
- **Related ADRs:** ADR-0001, ADR-0006, ADR-0010, ADR-0011, ADR-0015,
  ADR-0017, ADR-0020 (new)

## Problem

People sign in to the dashboard by pasting an API key (ADR-0010,
ADR-0015). That is fine for a demo and wrong for a company:

- A key is a long-lived secret that a person has to store somewhere. It
  ends up in a password manager at best and a text file or a chat message
  at worst.
- Whoever holds the key is the reviewer. There is no second factor, so a
  copied key can approve a send to a vendor.
- Keys never expire. When someone leaves, their access lasts until an
  administrator remembers to revoke the key.
- None of the company's own sign-in controls apply: no MFA, no
  Conditional Access, no sign-in logs in the identity provider.

The people who countersign are exactly the people whose sign-in matters
most. They should sign in the way they sign in to everything else at
work, with a Microsoft work account, and Countersign should decide what
each of them may do.

## Requirements

### M13-REQ-01: Configuration (ADR-0006)

- **M13-REQ-01a** Single sign-on is on when `COUNTERSIGN_OIDC_TENANT_ID`,
  `COUNTERSIGN_OIDC_CLIENT_ID` and `COUNTERSIGN_OIDC_CLIENT_SECRET` are all
  set. All three are listed in `CREDENTIAL_ENV_VARS`, so the test suite
  clears them before every test.
- **M13-REQ-01b** With none of them set, the dashboard signs people in
  with a key as it does today, and the sign-in page says that this is the
  demo mode and names the variables that turn single sign-on on.
- **M13-REQ-01c** With some but not all set, `web` refuses to start and
  names what is missing, as the connector registry does.
- **M13-REQ-01d** The tenant is one tenant ID (a GUID) or `consumers` for
  personal Microsoft accounts. `common` and `organizations` are refused,
  because they accept sign-ins from any tenant.
- **M13-REQ-01e** The client secret is left out of `Settings`' repr and
  stripped from logs, like every other secret.

### M13-REQ-02: Signing in with Microsoft

- **M13-REQ-02a** With single sign-on on, the sign-in page offers only
  "Sign in with Microsoft". It uses the authorization code flow with
  PKCE (S256), a random `state` and a random `nonce`.
- **M13-REQ-02b** `state`, `nonce` and the PKCE verifier are held
  server-side in a sign-in attempt that is bound to the browser by a
  cookie, used once, and ends after ten minutes.
- **M13-REQ-02c** A callback whose `state` does not match the browser's
  attempt, or whose attempt is used or expired, starts no session.
- **M13-REQ-02d** An error returned by Microsoft (the person cancelled,
  consent was refused) shows a plain message and starts no session.
- **M13-REQ-02e** Key sign-in to the dashboard is refused while single
  sign-on is on, for every role, even with a valid key.

### M13-REQ-03: Validating the ID token

- **M13-REQ-03a** The ID token's signature is checked against the
  tenant's published keys, with RS256 as the only accepted algorithm.
- **M13-REQ-03b** `iss` must be the configured tenant's issuer, `aud` the
  client ID, `exp` in the future and `nbf` and `iat` not in the future
  (with a small clock leeway), and `nonce` the attempt's nonce.
- **M13-REQ-03c** `tid` must be the configured tenant, and `oid` must be
  present.
- **M13-REQ-03d** A token that fails any check starts no session, and the
  log records which check failed but never the token.
- **M13-REQ-03e** A token signed with a key the cached key set does not
  hold makes one fresh fetch of the key set, so Microsoft's key rotation
  does not lock people out. A second miss is refused.

### M13-REQ-04: Who a Microsoft account is in Countersign

- **M13-REQ-04a** A Microsoft account is identified by its tenant ID and
  object ID (`tid`, `oid`), never by its email address or user name,
  which can change or be reassigned.
- **M13-REQ-04b** Signing in proves who someone is; it grants nothing. A
  Microsoft account that is not linked to an active principal gets no
  session, only the chance to enter an enrolment code.
- **M13-REQ-04c** Roles stay in Countersign's principals table, fixed for
  life (ADR-0010). Nothing in the ID token sets or changes a role.
- **M13-REQ-04d** One Microsoft account is linked to at most one
  principal, and one principal to at most one Microsoft account, both
  enforced by the database. So one person cannot hold two roles through
  one account.
- **M13-REQ-04e** Only people's roles (reviewer, auditor, admin) can be
  linked. An agent principal is software and cannot be enrolled.

### M13-REQ-05: Enrolment

- **M13-REQ-05a** `principals enrol NAME`, under an administrator's key,
  prints a one-time enrolment code for that principal. Only its hash is
  stored. It expires after 24 hours, and issuing a new one cancels the
  last.
- **M13-REQ-05b** After a successful Microsoft sign-in from an unlinked
  account, the dashboard asks for the code. The right code links the
  account to the principal, uses up the code and starts a session.
- **M13-REQ-05c** A wrong code is refused with one message whatever the
  cause. An attempt allows five tries, then ends.
- **M13-REQ-05d** `principals unlink NAME` removes a principal's link and
  ends its sessions. The principal can be enrolled again.
- **M13-REQ-05e** Issuing a code, linking and unlinking are in the audit
  log. `principals list` shows whether each principal is linked, by the
  account's user name at the time of linking, never by token contents.

### M13-REQ-06: Sessions (ADR-0015)

- **M13-REQ-06a** A single sign-on session is a server-side session as
  today, bound to the link instead of a key. Every request re-checks the
  session, the link and the principal, so unlinking or deactivating
  someone stops them on their next click.
- **M13-REQ-06b** The session cookie stays HttpOnly and SameSite=Strict,
  and the CSRF and origin checks are unchanged.
- **M13-REQ-06c** Starting and ending a session are audited with how the
  person signed in.

### M13-REQ-07: Software keeps its keys

- **M13-REQ-07a** The agent, the MCP server, the REST API and the
  management commands keep authenticating with keys, with or without
  single sign-on.
- **M13-REQ-07b** External calls to Microsoft go through the retry
  helper where a repeat is safe (the discovery document and the key set)
  and are made once where it is not (redeeming the code) (ADR-0011).

### M13-REQ-08: Evidence and documentation

- **M13-REQ-08a** A fake identity provider in `tests/fakes/` issues real
  RS256 tokens, so every check above is tested with no network and no
  credentials.
- **M13-REQ-08b** A live check against a real Microsoft sign-in is
  written up in `docs/sso-live-run.md`, with what it shows and what it
  does not.
- **M13-REQ-08c** ADR-0020 records the decision and partly supersedes
  ADR-0010 and ADR-0015. `docs/deployment.md`, `docs/user-guide.md`,
  `docs/architecture.md`, README and `docs/traceability.md` (JD-R5,
  JD-P4) are updated.

## Out of scope

- **Key expiry.** Machine keys should expire, but an expiring
  administrator key can lock everyone out, which ADR-0017 forbids. That
  needs its own decision and is planned as M14.
- **MFA checked by Countersign.** MFA and device rules belong in the
  tenant's Conditional Access policies, which apply to every sign-in to
  this app. Countersign does not read `amr` or `acr`, and the docs say
  that a tenant without Conditional Access gets no MFA from Countersign.
- **Roles from Entra app roles or groups.** A possible later step. It
  moves who-may-approve into the tenant's admin portal, and personal
  accounts cannot carry app roles.
- **Single sign-on for the command line or the REST API.** The admin
  commands still take a key; a device code sign-in for them is a later
  step.
- **Back-channel logout and SCIM.** A person disabled in Microsoft keeps
  their current session until it expires (at most eight hours) unless an
  administrator unlinks or deactivates them in Countersign.
- **Other identity providers** (Okta, Google). The flow is standard
  OpenID Connect, but only Microsoft is built and tested.
- **HTTPS.** The dashboard still serves 127.0.0.1 only (ADR-0015).
- **Break-glass dashboard access.** If Microsoft is down, nobody signs in
  to the dashboard and approvals wait. Nothing is sent without a
  countersignature, so an outage delays work and does not make it unsafe.

## Invariants touched

- **ADR-0001:** strengthened. One account maps to one principal, so a
  person cannot approve as a reviewer and act as another principal
  through the same account.
- **ADR-0006:** kept. No variables, no single sign-on, and every test runs
  against the fake provider.
- **ADR-0010 and ADR-0015:** partly superseded by ADR-0020 for how people
  sign in to the dashboard. Keys, their storage and principals are
  unchanged.
- **ADR-0017:** unaffected. Administrators keep working keys for the
  management commands.
