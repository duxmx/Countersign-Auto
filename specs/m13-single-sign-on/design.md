# M13: Single sign-on for people - Design

- **Status:** Shipped (frozen)
- **Implements:** M13-REQ-01 to M13-REQ-08

## Approach

Microsoft proves who someone is. Countersign decides what they may do.

```
browser            dashboard                        Microsoft
   | GET /sign-in/microsoft |                              |
   |----------------------->| new attempt: state, nonce,   |
   |                        | PKCE verifier (server-side)  |
   |<-- 303 + attempt cookie (Lax, 10 min) ---------------->|
   |                 authorize?code_challenge=...&state=... |
   |------------------------------------------------------->| person signs in,
   |<--------------- 303 /sign-in/callback?code&state ------| MFA, Conditional Access
   | GET /sign-in/callback  |                              |
   |----------------------->| check state against attempt  |
   |                        | redeem code + verifier ----->| token endpoint (once)
   |                        |<---------------- id_token ---|
   |                        | validate: RS256, iss, aud,   |
   |                        | exp, nbf, iat, nonce, tid    |
   |                        | (tid, oid) linked?           |
   |                        |   yes: start session         |
   |                        |   no: ask for enrolment code |
```

Nothing about the person comes from the token except `tid`, `oid` and,
for display at enrolment, `preferred_username`. Their role comes from the
principal the account is linked to.

## Configuration

| Variable | Meaning |
|---|---|
| `COUNTERSIGN_OIDC_TENANT_ID` | a tenant GUID, or `consumers` for the personal-account live check |
| `COUNTERSIGN_OIDC_CLIENT_ID` | the app registration's client ID |
| `COUNTERSIGN_OIDC_CLIENT_SECRET` | its client secret |

All three go in `CREDENTIAL_ENV_VARS`. `config.oidc_settings()` returns
nothing, the three values, or raises naming what is missing, and `web`
turns that into an `error:` line and exit 2 before it binds the port.

The redirect URI is `http://localhost:<port>/sign-in/callback`, built
from the port `web` serves on. Microsoft accepts plain HTTP only for
`localhost`, so with single sign-on on, `web` prints the `localhost` URL,
and a sign-in started from `127.0.0.1` is first redirected to the same
path on `localhost`, so the attempt cookie and the callback share a host.

## Data (migration 0008)

```sql
principal_identities (
    id, principal_id, tenant_id, object_id,
    username,          -- preferred_username at linking, for display only
    linked_at, linked_by, unlinked_at, version
)
-- one live link per account and per principal:
UNIQUE (tenant_id, object_id) WHERE unlinked_at IS NULL
UNIQUE (principal_id)         WHERE unlinked_at IS NULL
-- a trigger lets a link only be ended, once (like web_sessions)

enrolment_codes (
    id, principal_id, code_hash, created_at, expires_at,
    used_at, cancelled_at, created_by, version
)

sign_in_attempts (
    id, token_hash,                 -- the attempt cookie, hashed
    state, nonce, code_verifier,
    created_at, expires_at, used_at,
    tenant_id, object_id, username, -- set once the token is valid but
                                    -- the account is not linked yet
    code_tries, version
)
```

`web_sessions` is rebuilt so that `api_key_id` becomes nullable and a new
`identity_id` column is added, with `CHECK` that exactly one of the two is
set. SQLite cannot change a column's nullability in place, so the
migration copies the table, and recreates its index and the
`web_sessions_only_end` trigger with `identity_id` added to it.
`current_session` joins whichever of the key or the link the session was
started with and checks that it is still live.

Every write to these rows is version-checked (ADR-0003). Linking and
unlinking go through the audit log; attempts do not, because they are
not actions on a record, and the structured log covers failed sign-ins.

## Code

| Layer | Adds |
|---|---|
| `auth/oidc.py` | `Provider`: discovery, the key set cache, the authorize URL, code redemption, `validate_id_token`; pure apart from one `HttpService` |
| `auth/identities.py` | links, enrolment codes and attempts: create, find, use, end |
| `auth/sessions.py` | `sign_in_with_identity`; `current_session` checks either kind |
| `operations.py` | `issue_enrolment_code`, `unlink_identity`, both `principal.manage`; the listing gains each principal's link |
| `web/app.py` | `/sign-in/microsoft`, `/sign-in/callback`, `/sign-in/enrol`; the sign-in page in either mode; key sign-in refused under single sign-on |
| `__main__.py` | `principals enrol NAME`, `principals unlink NAME` |
| `tests/fakes/oidc.py` | a fake Microsoft: discovery, key set and token endpoint over `httpx2.MockTransport`, signing real RS256 tokens with keys it makes per test |

`PyJWT[crypto]` is pinned in `requirements.txt`. It and `cryptography`
already arrive with the MCP SDK; the pin is there because Countersign now
imports them directly.

## Decisions

**Validating the token.** `jwt.decode` with `algorithms=["RS256"]`, the
key chosen by the token's `kid` from the cached key set, `audience` the
client ID, `issuer` the tenant's issuer, `require` on `exp`, `iat`,
`nbf`, `nonce`, `tid` and `oid`, and a 60-second leeway. Then `nonce` and
`tid` are compared by hand. The issuer is `https://login.microsoftonline.com/<tid>/v2.0`,
checked against the discovery document's `issuer` when that is fetched.
For `consumers` the tenant ID is Microsoft's fixed personal-account
tenant. The code flow lets a client skip the signature check, because
the token came straight from the token endpoint over TLS; I check it
anyway, because the check costs nothing and a mistake elsewhere (a token
taken from the wrong place) would then still be caught.

**Microsoft calls and retries (ADR-0011).** Discovery and the key set are
GETs that change nothing, so they go through the retry helper and are
cached: discovery for the life of the process, the key set for 24 hours.
An unknown `kid` refetches the key set once. Redeeming the code is not
retried: a code works once, and a retry after a lost response would only
get `invalid_grant`. A failure there is shown as "sign-in did not
complete, try again".

**The attempt cookie is SameSite=Lax; the session cookie stays Strict.**
Microsoft sends the person back with a top-level GET from its own site.
A Strict cookie is not sent on that request, so the attempt cookie must
be Lax. It holds no authority by itself: it only names the attempt, which
is used once and ends after ten minutes.

**A continue page after the callback.** The callback sets the Strict
session cookie. If it then redirected to `/`, browsers treat the redirect
as part of the cross-site navigation and leave the Strict cookie off, so
the person would land on the sign-in page again. The callback therefore
answers with a short page whose link (and a meta refresh, which the
content security policy allows, since it is not a script) goes to `/`
from the dashboard's own origin.

**Enrolment codes.** Twenty characters from Crockford's base32, shown in
groups of five (100 bits), so they can be read out or pasted, and cannot
be guessed in five tries. Only SHA-256 is stored, as for keys (ADR-0010).
The enrolment form is a POST, so it carries the origin check and is
bound to the browser by the attempt cookie.

**One message for every refusal.** Whether the code was wrong, used,
expired or for someone else, the page says the same thing, as key
sign-in does (ADR-0010). The log says which.

**Agents cannot be enrolled.** An agent principal is software. Letting a
person link to it would let a person act as the agent, and the agent
proposes what a reviewer approves (ADR-0001).

## Alternatives considered

| Option | Why not |
|---|---|
| Keep keys, add TOTP in Countersign | Builds a second, weaker identity system next to the company's. Leavers, MFA resets and lost phones would all be Countersign's problem. |
| MSAL for Python | Microsoft's library does the flow well, but brings its own HTTP stack around the retry helper and logging, and hides the checks I want each to have a test. PyJWT is already installed. |
| State in a signed cookie | Needs a signing secret, which ADR-0015 rejected for sessions for the same reasons: it breaks zero credentials or changes every restart, and cannot be revoked. |
| Link by email or user name | Both can change and be reassigned to someone else. Microsoft says not to authorise on them. |
| Create a principal on first sign-in | Everyone in the tenant could then get in, and someone would still have to choose their role. An enrolment code makes an administrator decide, in the audit log. |
| `response_mode=form_post` | A cross-site POST: the origin check (rightly) refuses it, and a Lax cookie is not sent with it. The query string carries only a one-time code. |
| Keep key sign-in next to Microsoft | The weaker door stays open, and a stolen key still works without MFA. |
| `common` or `organizations` tenant | Accepts any tenant's accounts and makes the issuer check a pattern instead of a value. |

## Risks and open questions

- **Personal accounts.** I expect ID tokens for personal Microsoft
  accounts to carry `oid` and the fixed personal tenant as `tid`; the
  live check confirms it. If they do not, the live check needs a work
  tenant, and `consumers` support is dropped.
- **`localhost` and `127.0.0.1`.** The app registration must list the
  `localhost` redirect exactly. The live check confirms the redirect
  from `127.0.0.1` and the continue page in a real browser; the test
  client does not apply SameSite rules.
- **A new app registration.** The live check needs a Web app
  registration with a client secret, separate from the mail one, asking
  only for `openid profile`. I create it in the Azure portal and keep the
  secret outside the repo.
- **The fake provider proves my code agrees with my reading of the
  specification.** Only the live check shows it agrees with Microsoft.
- **Up to eight hours after a leaver is disabled.** Recorded as a gap,
  with unlinking as the immediate fix.

## Verification

| Requirement | How it is shown |
|---|---|
| M13-REQ-01 | `tests/test_config.py`: all, none, some; `common` refused; secret not in repr or logs; credential guard test |
| M13-REQ-02 | `tests/test_web_sso.py` against the fake provider: the authorize URL's PKCE, state and nonce; a wrong, used or expired state; a Microsoft error; a valid key refused under single sign-on |
| M13-REQ-03 | `tests/test_oidc.py`: one test per check, each with a token that fails only that check, including `alg: none`, HS256 signed with the public key, an unknown `kid` then rotation, a second unknown `kid` |
| M13-REQ-04 | `tests/test_identities.py`: the unique links in the database, unlinked account gets no session, agent refused, role unaffected by token claims |
| M13-REQ-05 | `tests/test_identities.py`, `tests/test_cli_admin.py`, `tests/test_web_sso.py`: code once, expiry, cancelled by a new code, five tries, unlink, audit entries |
| M13-REQ-06 | `tests/test_auth_sessions.py`, `tests/test_web_sso.py`: unlink and deactivate end sessions at once; cookie flags; CSRF unchanged; migration keeps old key sessions working |
| M13-REQ-07 | the existing API, MCP and CLI suites unchanged with single sign-on configured; retry counts in `tests/test_oidc.py` |
| M13-REQ-08 | `tests/fakes/oidc.py`; `docs/sso-live-run.md`; ADR-0020 |
