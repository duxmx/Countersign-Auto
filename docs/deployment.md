# Deployment guide

How to install, configure, run, back up and upgrade Countersign on one
machine. I ran the commands here on a fresh clone on Windows with Python
3.11 before committing this guide, except the macOS and Linux install line
and `git pull`. I added the `principals` and `keys` commands later and ran
them against a scratch database. The single sign-on section says how far I
have run that.

## What this supports

Countersign runs on **one machine, for local use**. The dashboard and the
REST API listen on `127.0.0.1` only, over plain HTTP, with no option to
listen elsewhere (ADR-0015). That is a limit, not a default to change:

- **No HTTPS.** The session cookie cannot be marked `Secure` without it, so
  the dashboard must not be reachable from another machine.
- **No rate limiting of requests in general.** Wrong keys are throttled,
  ten a minute per key prefix, on the dashboard's key sign-in and the API
  (ADR-0023); nothing else is.
- **No secrets manager.** Keys and credentials come from environment
  variables.
- **SQLite only.** One database file, on the same machine as every process
  that uses it. PostgreSQL is later work.

Serving it to other machines, for example behind a reverse proxy that
adds HTTPS, is not designed for and has not been tried.

## Requirements

- Python 3.11 or newer (CI tests 3.11 and 3.13).
- git, to get the code.
- Nothing else. No database server, no account with any service. With no
  configuration, mail and ticketing are in-memory mocks and extraction uses
  rules (ADR-0006).

## Install

```bash
git clone <repository URL> countersign
cd countersign
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt      # Windows
# .venv/bin/python -m pip install -r requirements.txt        # macOS and Linux
```

`requirements.txt` holds what Countersign needs to run, as version
ranges; `requirements-dev.txt` adds pytest and ruff for the checks. For an
install that is the same every time, `requirements.lock` pins every
package to one version and checks each download against its hash:

```bash
python -m pip install --require-hashes -r requirements.lock
```

### In a container

```bash
docker compose up
```

builds an image from the lock file, creates the database with the demo
principals and the synthetic requests on first start, prints the demo keys
once in the log, and serves the dashboard at http://localhost:8000/. The
database lives in a named volume; `docker compose down --volumes` deletes
it. The demo keys expire after 90 days like any others; after that,
`docker compose exec countersign python -m countersign keys recover admin`
prints a new administrator key, or a new volume starts the demo again. I
have not run that in a container. The container runs as a user that is not root, on a read-only file
system, and its port is published on this machine's loopback only
(ADR-0021). To use it with single sign-on or the live connectors, pass the
variables below to the service.

I have not run the container on my own machine, which has no Docker. CI
builds it and starts it on every push.

Countersign runs from source, so `src` must be on the Python path for every
command below:

```bash
export PYTHONPATH=src                # PowerShell: $env:PYTHONPATH = "src"
```

## Configure

Everything is read from environment variables. Every one is optional.

| Variable | Default | Does |
|---|---|---|
| `COUNTERSIGN_DB` | `data/countersign.db` in the repository | where the database file lives; its folder is created if missing |
| `COUNTERSIGN_LOG_LEVEL` | `INFO` | log level for every command |
| `COUNTERSIGN_AGENT_API_KEY` | none | the key `agent` and `demo` run under; needed for both |
| `COUNTERSIGN_ASSISTANT_API_KEY` | none | the key `mcp` serves a model under; needed for `mcp` |
| `COUNTERSIGN_ADMIN_API_KEY` | none | the key `principals` and `keys` run under; needed for both |
| `ANTHROPIC_API_KEY` | none | switches extraction from rules to Claude, with rules as the fallback |
| `COUNTERSIGN_LLM_MODEL` | `claude-opus-5-5` | the Claude model for extraction |
| `COUNTERSIGN_ASSISTANT_MODEL` | `claude-haiku-5-5` | the Claude model the assistant command uses |
| `SERVICENOW_INSTANCE_URL`, `SERVICENOW_USERNAME`, `SERVICENOW_PASSWORD` | none | all three switch tickets from the mock to ServiceNow |
| `COUNTERSIGN_SERVICENOW_TABLE` | `incident` | the ServiceNow table tickets are filed in |
| `COUNTERSIGN_SERVICENOW_PRIORITIES` | `high=2/2,medium=3/2,low=3/3` | the urgency and impact each ticket priority is filed with (`docs/connectors.md`) |
| `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `GRAPH_MAILBOX` | none | all four switch mail from the mock to Microsoft Graph |
| `COUNTERSIGN_OIDC_TENANT_ID`, `COUNTERSIGN_OIDC_CLIENT_ID`, `COUNTERSIGN_OIDC_CLIENT_SECRET` | none | all three switch the dashboard from key sign-in to Microsoft sign-in (below) |

Setting only some of a service's variables is an error, not a quiet
fallback to the mock, so no one believes tickets are being filed when they
are not. `docs/connectors.md` gives the permissions each live service needs.

**I have never run the Graph connector's app-only sign-in against a live
tenant.** I have run the Claude extractor's API path once, with Haiku,
on the evaluation set (`docs/evaluation.md`). I have run
the Graph connector once by hand against a personal mailbox, signed in as
myself (`docs/graph-live-run.md`), and the ServiceNow connector only by
hand, on one developer instance (`docs/servicenow-live-run.md`).
They are tested against emulators and a stubbed client. Try them on a test
tenant, a developer instance and a throwaway mailbox before anything
real.

## Create the database and the keys

```bash
python -m countersign init --with-demo-principals
```

This creates the database, applies the schema, and creates five
principals, printing each one's key **once**:

| Principal | Role | Used for |
|---|---|---|
| `admin` | admin | managing principals and keys |
| `agent` | agent | `COUNTERSIGN_AGENT_API_KEY`, the scheduled agent |
| `assistant` | agent | `COUNTERSIGN_ASSISTANT_API_KEY`, the MCP server, so a model's actions are recorded under their own name |
| `reviewer` | reviewer | a person who approves and rejects |
| `auditor` | auditor | a person who reads everything and decides nothing |

Only a hash of each key is stored, so a lost key cannot be shown again.
Store them in a password manager as they are printed. `init` refuses to run
on a database that already has principals.

Every key expires, 90 days after it is issued unless you choose otherwise
(ADR-0022). `init` prints the date. Issue each key's replacement before
then (below).

`init` with `--with-demo-principals` is a quick start. Without it, `init`
creates only the administrator, and you add the rest yourself (below).

## Manage principals and keys

An administrator manages principals and keys from the command line, with
its key in `COUNTERSIGN_ADMIN_API_KEY`. It is read from the environment,
never from an argument, which would leave it in shell history.

```bash
export COUNTERSIGN_ADMIN_API_KEY=<the admin key>
python -m countersign principals list
python -m countersign principals add jo.rivera --role reviewer   # prints its first key once
python -m countersign keys issue reviewer                        # another key; the old one still works
python -m countersign keys issue agent --days 30                 # one that lasts 30 days, not 90
python -m countersign keys revoke 10bc8ea5                       # by prefix; it stops working at once
python -m countersign principals deactivate auditor              # every key of auditor stops working
```

`principals list` shows each principal's role and state, and each key by
its prefix, never the key:

```
reviewer   reviewer  active
  key 10bc8ea5  issued 2026-12-14 07:55 UTC  revoked 2026-12-14 07:55 UTC
  key 00d12e9d  issued 2026-12-14 07:55 UTC  expires 2027-03-14 07:55 UTC
agent      agent     active
  key 4be07c1a  issued 2026-09-20 10:02 UTC  EXPIRED 2026-12-19 10:02 UTC
  key 9f3320d6  issued 2026-12-01 10:05 UTC  expires 2026-12-31 10:05 UTC  (soon: issue its replacement)
auditor    auditor   deactivated
  key da7c13b4  issued 2026-12-14 07:55 UTC  expires 2027-03-14 07:55 UTC
```

(An illustration of the format, with made-up prefixes and dates.)

- **Names** are 1 to 64 letters, digits, `.`, `_` or `-`, starting with a
  letter or digit. A principal's name and role never change; for a new
  role, add a new principal.
- **Rotating a key**: `keys issue`, put the new key in place, then `keys
  revoke` the old prefix.
- **Every key expires** (ADR-0022): after 90 days, or the 1 to 365 you
  give with `--days`. The date is fixed when the key is issued and cannot
  be changed, so renewing means rotating. An expired key is refused
  everywhere, like any other bad key, and the log says `expired` with its
  prefix. `principals list` marks a key within 14 days of its expiry.
  Nothing else warns you: a scheduled agent stops when its key expires,
  so put the date in a calendar.
- **If every administrator key has expired**, nobody can issue a new one
  the usual way. `python -m countersign keys recover <administrator>`
  needs no key and prints a new one for that administrator. It is refused
  while any administrator key still works, it only restores an
  administrator that already exists, and the audit log records it under
  the name `local-recovery!`, which no principal can have. Anyone who can
  run it can already edit the database file, so protect that file.
- **A leaked key**: revoke it at once with `keys revoke`. If it was the
  only key of that principal, issue a new one first if the principal still
  needs to work. Revoked keys stop working on their next use, on the
  dashboard, the REST API, the MCP server and the agent.
- **Nobody can lock themselves out** (ADR-0017): no principal can
  deactivate itself or revoke its own last working key (one that is
  neither revoked nor expired), so an administrator keeps a way in until
  its keys expire. Removing an administrator takes
  another administrator.
- Every change is in the audit log under the administrator's name.
- Exit codes: 0 done, 1 refused (with the reason on stderr), 2 a missing
  or wrong key.

An administrator can issue a key for a reviewer and use it. That is
recorded, not prevented (ADR-0010). With single sign-on on, such a key
opens no dashboard; an administrator could still enrol a second Microsoft
account they control, which is recorded too (ADR-0020).

## Sign people in with Microsoft

Without the three `COUNTERSIGN_OIDC_*` variables, people sign in to the
dashboard with a key, and the sign-in page says this is the demo mode.
For real use, people sign in with their Microsoft work account instead
(ADR-0020). Microsoft checks who they are, with the organisation's own
rules; Countersign decides what each account may do. Once it is on, no key
opens the dashboard. Keys stay for the agent, the MCP server, the REST API
and the commands on this page.

**I have tested this against a fake Microsoft that signs real tokens, and
in a real browser against that fake (`scripts/sso_browser_check.py`). I
have run it twice against Microsoft itself, with a personal account rather
than a work one (`docs/sso-live-run.md`), so a company's own sign-in
rules have not taken part.**

1. **Register the dashboard** in the Microsoft Entra admin center, under
   App registrations, as its own app, separate from any mail app:
   - Supported account types: accounts in this organisational directory
     only.
   - Redirect URI: platform **Web**,
     `http://localhost:8000/sign-in/callback` (with your port if not
     8000). Microsoft accepts plain HTTP only for `localhost`, so people
     open the dashboard at `http://localhost:8000/`, not `127.0.0.1`.
   - A client secret, under Certificates & secrets. Note when it expires.
   - No API permissions beyond signing in: the dashboard asks only for
     `openid profile`.
2. **Set the variables** where you run `web`: the directory (tenant) ID,
   the application (client) ID and the secret's value. Only one tenant's
   ID is accepted; `common` and `organizations` are refused, because they
   let any organisation's accounts in. `consumers` (personal Microsoft
   accounts) is accepted for testing only.
3. **Require MFA in Conditional Access** for this app. Countersign does not
   check MFA itself; it relies on the tenant's policies, which apply to
   every sign-in to the app.
4. **Enrol each person.** An account Microsoft signs in gets nothing until
   it is linked to a principal:

   ```bash
   python -m countersign principals add jo.rivera --role reviewer
   python -m countersign principals enrol jo.rivera    # prints a one-time code
   ```

   Give the code to the person yourself, or over a channel you trust. On
   their first sign-in the dashboard asks for it; it links their account
   to the principal and is used up. A code lasts 24 hours, and a new one
   cancels the last. `principals add` also prints a key: a person who signs
   in with Microsoft does not need it, so revoke it with `keys revoke`.
5. **Unlink someone** to stop them at once:

   ```bash
   python -m countersign principals unlink jo.rivera
   ```

   Their session stops on their next click. `principals list` shows each
   link by the user name seen when it was made.

`web` refuses to start if only some of the three variables are set, and
says which are missing.

What it does not do:

- It does not check MFA itself, and a personal Microsoft account cannot be
  held to an organisation's policies.
- Someone disabled in Microsoft keeps a session they already have until it
  expires, at most eight hours, unless you unlink or deactivate them here.
- The commands on this page still take an administrator's key.
- If Microsoft is down, nobody can sign in to the dashboard, and approvals
  wait. Nothing is sent without a countersignature, so nothing unsafe
  happens meanwhile.

## Run

Three long-running commands share the database. Run each in its own
terminal or service, all with the same `PYTHONPATH` and `COUNTERSIGN_DB`.

**The agent**, which polls mail, plans requests, executes what was approved
and tracks tickets:

```bash
export COUNTERSIGN_AGENT_API_KEY=<the agent key>
python -m countersign agent --interval 60     # every 60 seconds, until stopped
python -m countersign agent --once            # one run, for a scheduler such as cron or Task Scheduler
```

Each run prints a one-line JSON summary to stdout. Every step is safe to
repeat, so a second run, or a run after a crash, does no harm.

**The dashboard and the REST API**, on one port:

```bash
python -m countersign web                     # http://127.0.0.1:8000/, or http://localhost:8000/ with single sign-on
python -m countersign web --port 8080
```

**The assistant**, which runs a model against Countersign's tools in the
Claude Agent SDK's loop, with no other tools (ADR-0024):

```bash
pip install -r requirements-assistant.txt              # once; the SDK is not in requirements.txt
export COUNTERSIGN_ASSISTANT_API_KEY=<the assistant key>
export ANTHROPIC_API_KEY=<a Claude API key>
python -m countersign assistant                        # works the inbox once and reports
python -m countersign assistant --task "list all requests in status received"
```

The model is `claude-haiku-5-5` by default (`--model` or
`COUNTERSIGN_ASSISTANT_MODEL` to change it). The run stops at 40 turns or
0.50 USD by default (`--max-turns`, `--max-cost`). Without the SDK, the
assistant's key, or an Anthropic API key, the command says which is
missing and exits 2. The tools extract with the rules, not Claude, so each
assessment is not a second model call.

I have not run the assistant command against the live API; its tests use a
scripted stand-in. A free dry check (`scripts/assistant_dry_check.py`)
confirms the real SDK gives the model only Countersign's tools.

**The MCP server** is not started by hand. A model's host, such as Claude
Code, launches `python -m countersign mcp` with
`COUNTERSIGN_ASSISTANT_API_KEY` set; `docs/mcp.md` shows how. The
assistant command also starts one as a child process.

To see it all working without any outside system, `python -m countersign
demo` runs the agent once over twelve synthetic emails and fills the queue.

## Logs and monitoring

- **Logs** are JSON lines on stderr, one object per event. Every secret
  that is set (the three Countersign keys, the Anthropic key, the ServiceNow
  password, the Graph client secret and the sign-in client secret) is
  stripped from any line it appears in. The connectors and the sign-in are
  tested to log none of them in the first place
  (`test_no_credential_reaches_the_log`,
  `test_no_secret_code_or_token_reaches_the_log`). A refused Microsoft
  sign-in is logged with the check it failed, never with the token.
- **Health**: `GET http://127.0.0.1:8000/api/v1/health` answers
  `{"status": "ok"}` when the database answers, and 503 when it does not.
  It needs no key, so a supervisor can poll it.
- **Counts**: `GET /api/v1/monitor`, with any key, gives requests by status,
  open requests by tier, how many proposals are waiting and how long the
  oldest has waited. The dashboard's Requests page shows the counts too.
- **The agent's summary** counts new requests, plans, executions, failures,
  unknown outcomes and problems for each run. A non-zero `unknown` means a
  reviewer has an outcome to settle on the dashboard.

## Back up

The database is one file plus, while any process has it open, two
companions: `countersign.db-wal` and `countersign.db-shm`. Either stop every
process and copy all three, or take a consistent copy while it runs with
SQLite's online backup:

```bash
python -c "import sqlite3; s = sqlite3.connect('data/countersign.db'); d = sqlite3.connect('backup.db'); s.backup(d); d.close(); s.close()"
```

The backup holds key hashes, the audit log and every email received, so
keep it as carefully as the live file. Restoring is copying the backup back
while nothing is running.

## Upgrade

```bash
git pull
.venv/Scripts/python -m pip install -r requirements.txt
```

The next command to open the database applies any new migrations, each in
its own transaction, so a failed migration leaves the database at the last
version that fully applied. Back up first: code older than the database
refuses to open it (a command says so and exits with status 2), so going
back to an older version of the code means restoring the backup taken
before the upgrade.

Migration 0009 gives every key an expiry (ADR-0022). Keys that exist when
it runs get 90 days from that moment, so nothing stops working on the day
of the upgrade; check `principals list` afterwards and plan the rotation.

Migration 0007 gives the database a random id that ticket keys carry from
then on (ADR-0011). Proposals made before it keep their old key, so one
already filed is still found.

Migration 0008 adds single sign-on's tables and rebuilds the sessions
table so a session can belong to a key or a Microsoft account. Sessions
open at the time keep working, and keep their numbers, which the audit
log cites.

## Before trusting it with real data

- [ ] Single sign-on set up, so people sign in with Microsoft and not with
      keys, with MFA required for the app in Conditional Access.
- [ ] Keys stored in a password manager, and `.env` files, if used, kept
      out of version control.
- [ ] The machine's firewall leaves the dashboard port closed to the
      network, as the code already only listens on `127.0.0.1`.
- [ ] Each live connector tried against a test system first.
- [ ] Principals from `--with-demo-principals` that nobody uses deactivated
      with `principals deactivate`.
- [ ] A backup taken and restored once, to prove it works.
- [ ] Someone named to watch for `unknown` outcomes and settle them.
