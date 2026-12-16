# Signing in with Microsoft: two live runs

On 15 December 2026 I signed in to the dashboard through Microsoft itself,
for the first time. Until then the sign-in had only met a fake Microsoft
written from the same public documentation as the code
(`tests/fakes/oidc.py`), which cannot catch a misreading the two share,
and a real browser against that fake (`scripts/sso_browser_check.py`).

This page records what I ran, what held, and what it does not show. It is
evidence from two runs with one account, not a test that runs in CI.

## Why a personal account

Countersign is built for a company's Microsoft Entra tenant, where people
sign in with work accounts under the company's own rules. I don't have an
organisation's tenant, so I used a personal Microsoft account: the same
test account as the Graph run (`docs/graph-live-run.md`), signing in
through `consumers`, the tenant every personal account belongs to.

The flow, the token and every check on it are the same. What a personal
account cannot show is the company's side: Conditional Access, MFA
required by policy, and a tenant ID of its own (see the last section).

I registered the dashboard as a new app in the same free Azure directory,
separate from the mail app, so a leak of one app's secret gives no access
the other app has:

- Supported account types: personal Microsoft accounts only.
- Redirect URI: platform Web, `http://localhost:8000/sign-in/callback`.
- A client secret, kept in a file outside the repository. I deleted it
  in the portal after the run, so the app has no secret now and cannot
  sign anyone in until it is given a new one.
- No API permissions added. The dashboard asks only for `openid profile`.

## How I ran it

On a scratch database, deleted after the run, I created the demo principals,
ran the demo to fill the queue with synthetic requests, and issued an
enrolment code for `reviewer`:

```bash
python -m countersign init --with-demo-principals
python -m countersign demo
python -m countersign principals enrol reviewer
```

I started `python -m countersign web` with the three `COUNTERSIGN_OIDC_*`
settings loaded from the file, without printing them. It said:

```text
Dashboard: http://localhost:8000/ (people sign in with Microsoft; Ctrl+C to stop)
```

I then opened the dashboard in my own browser, chose **Sign in with
Microsoft**, signed in at Microsoft as the test account, typed the
enrolment code when asked, looked at the queue, the requests and the audit
trail, and signed out. What follows comes from the database and the
dashboard's log afterwards. The client secret, the client ID, the
account's object ID and its address are left out.

## Result

Everything held on the first attempt.

| Step | Result |
|---|---|
| The sign-in page | offered only **Sign in with Microsoft**; no key field |
| A pasted reviewer key | refused with 403; no session |
| Starting from `http://127.0.0.1:8000/` | redirected to the same path on `localhost`, so the cookie and the callback share a host |
| Going to Microsoft | 303 to `https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize`, with an attempt cookie that is HttpOnly, SameSite=Lax, path `/sign-in`, ten minutes |
| Microsoft's discovery document | fetched; its issuer was the one the code expects for personal accounts, so the issuer check is against a fixed value |
| Coming back from Microsoft | the attempt cookie came back with the redirect from Microsoft's site; state matched |
| Redeeming the code | HTTP 200 at the first attempt; no retry |
| Microsoft's signing keys | fetched once, after the code was redeemed |
| The ID token | passed every check: RS256 signature, issuer, audience, times, nonce, tenant, object ID |
| `tid` | `9188040d-6c67-4c5b-b112-36a304b66dad`, Microsoft's fixed tenant for personal accounts |
| `oid` | present, a GUID, as for work accounts |
| `preferred_username` | present, the account's address, shown on the enrolment page |
| An account nobody has linked | given the enrolment form and no session |
| The enrolment code | accepted at the first try; the account linked to `reviewer`, with `reviewer` as the actor, since they enrolled themselves |
| The session | started with `{"method": "microsoft"}` in the audit log; the queue, requests and audit pages opened under it |
| Signing out | ended the session in the database |

The audit log of the run, in order (times UTC):

```text
07:25:36  admin     enrolment_code.issued  for reviewer, expires the next day
07:27:32  reviewer  identity.linked        to the test account
07:27:32  reviewer  session.start          method microsoft
07:27:59  reviewer  session.end
```

And the dashboard's calls to Microsoft, from its log:

```text
discovery     GET   200  ok
redeem code   POST  200  ok
signing keys  GET   200  ok
```

## What it found

No fault. It answered the plan's two open questions about personal
accounts (`specs/m13-single-sign-on/design.md`):

- **Personal accounts carry `oid` and the fixed personal tenant as
  `tid`**, so `consumers` works for testing, and the code needs no special
  case for it beyond knowing that tenant's ID.
- **Microsoft accepts `http://localhost` as a Web redirect URI** for an app
  with a client secret, and sends the browser back to it with the code in
  the query, as the design expects.

## A second run: returning, and deciding

The first run ended at enrolment, and the app's client secret was deleted
afterwards. On 16 December 2026 I made a new secret, kept it out of sight
this time, and ran again on a fresh scratch database to cover the two
things the first run left out.

| Step | Result |
|---|---|
| First sign-in and enrolment, again | held, as in the first run |
| Signing in again as a linked account | no code asked for: Microsoft sent the browser back, the continue page moved it on, and the queue opened. Three sign-ins went this way |
| The continue page | the Strict session cookie was sent on the navigation it starts, in my own browser, coming back from Microsoft's own site |
| Microsoft's signing keys | fetched once for four sign-ins; the cached set was used for the rest |
| A decision under a Microsoft session | I approved a questionnaire email; the audit log names `reviewer` and the proposal moved to approved |

The audit log of the second run (times UTC):

```text
14:53:00  admin     enrolment_code.issued  for reviewer
14:56:13  reviewer  identity.linked        to the test account
14:56:13  reviewer  session.start          method microsoft
14:56:18  reviewer  session.end
14:56:21  reviewer  session.start          method microsoft
14:56:32  reviewer  session.end
14:59:03  reviewer  session.start          method microsoft
15:16:35  reviewer  session.start          method microsoft
15:16:47  reviewer  action.approved        proposal A-0001, proposed by agent
```

The dashboard's calls to Microsoft: discovery once, signing keys once,
and four codes redeemed, each 200 at the first attempt.

## What it does not show

- **A company's tenant.** Conditional Access, MFA required by policy, a
  tenant ID of the company's own and an administrator's consent did not
  take part. A personal account cannot be held to a company's policies.
- **Failure paths.** Microsoft refusing a code, a rotated signing key, a
  cancelled sign-in and an unreachable Microsoft are tested against the
  fake only.
- **Repeatability.** A person has to sign in, so this does not run in CI.
