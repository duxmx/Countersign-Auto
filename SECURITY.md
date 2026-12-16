# Security

Countersign is a portfolio project that runs on one machine. It is not a
hosted service, and it has had no outside security review. This page says
what it defends, what it does not, and how to report a problem.

## The model

- **A person countersigns every action.** Nothing reaches mail or
  ticketing without an approval, what is sent is exactly what was
  approved, and nobody approves their own proposal. The database refuses
  it, whatever the role (ADR-0001, ADR-0012).
- **The agent and the language model cannot approve.** Approving is a
  permission no proposing role holds, and neither the MCP server nor the
  REST API has a way to decide an action (ADR-0013, ADR-0016). The
  model-driven assistant reaches Countersign only through the MCP server,
  with no built-in tools and nothing from the machine (ADR-0024).
- **Email is untrusted.** Text from outside the company is escaped on
  every page, marked as outside text, and passed to a model only as
  data. The model's answer must fit a schema, a vendor name it gives
  must appear in the email, and the risk tier comes from written rules,
  not from the model (ADR-0005, ADR-0008).
- **Unknown is risky.** A fact the email does not state raises the
  score (ADR-0007).
- **People sign in with Microsoft; keys are for software.** ID tokens
  are checked for signature, issuer, audience, times, nonce and tenant,
  and an account reaches a role only through a one-time enrolment code
  (ADR-0020). Keys are 256-bit random values stored as SHA-256 hashes,
  shown once (ADR-0010).
- **The dashboard** has no JavaScript and a content security policy with
  no script source, server-side sessions, a CSRF token and an origin
  check on every form, a limit on form size, and answers only to its own
  host names (ADR-0014, ADR-0015).
- **The audit log is append-only**, enforced by database triggers
  (ADR-0004).
- **Logs** never carry credentials, headers or bodies, and known secret
  values are replaced if one slips into a line.

Each ADR in `docs/adr/` names the tests that enforce it.

## Known limits

- **No HTTPS.** The dashboard and the API listen on 127.0.0.1 only, over
  plain HTTP, so the session cookie is not marked `Secure`. Serving
  other machines needs a TLS-terminating proxy and a code change first.
- **Only wrong keys are throttled.** Ten wrong guesses a minute at one
  key's prefix, then 429 for that prefix (ADR-0023). Nothing limits
  requests in general. Someone who knows a key's prefix can keep its
  holder out; the way out is a new key. The length of a key, not the
  throttle, is what makes guessing impractical.
- **Nothing warns before a key expires.** Every key has a fixed lifetime
  of at most a year (ADR-0022) and the list of keys marks one that is
  close, but nobody is told unless they look.
- **Recovery is as protected as the database file.** When every
  administrator key has expired, a local command restores one
  administrator and records it in the audit log. It needs no secret, only
  the ability to run against the file.
- **A person disabled in Microsoft keeps a session** for up to eight
  hours unless an administrator unlinks them.
- **A model can still be misled by an email** into reading its facts
  wrongly. The limits above bound what that can do: it cannot invent a
  vendor, set a tier or approve, and a reviewer sees the email beside
  what was read from it.
- **The database file is not encrypted.** Whoever can read the file can
  read every request and the audit log.
- Single sign-on has been run against Microsoft with a personal account
  only, never a company's tenant (`docs/sso-live-run.md`).

`docs/deployment.md` has the checklist to go through before trusting it
with real data.

## Reporting a problem

Please do not open a public issue for a vulnerability. Use GitHub's
**Report a vulnerability** button under the repository's Security tab, so
the report stays private until it is fixed.
