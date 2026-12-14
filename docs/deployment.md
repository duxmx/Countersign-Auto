# Deployment guide

How to install, configure, run, back up and upgrade Countersign on one
machine. The commands here were run on a fresh clone on Windows with
Python 3.11 before this guide was committed, except the macOS and Linux
install line and `git pull`.

## What this supports

Countersign runs on **one machine, for local use**. The dashboard and the
REST API listen on `127.0.0.1` only, over plain HTTP, with no option to
listen elsewhere (ADR-0015). That is a limit, not a default to change:

- **No HTTPS.** The session cookie cannot be marked `Secure` without it, so
  the dashboard must not be reachable from another machine.
- **No rate limiting** on the dashboard's sign-in or the API.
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

`requirements.txt` holds what Countersign needs to run;
`requirements-dev.txt` adds pytest and ruff for the checks.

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
| `ANTHROPIC_API_KEY` | none | switches extraction from rules to Claude, with rules as the fallback |
| `COUNTERSIGN_LLM_MODEL` | `claude-opus-5-5` | the Claude model for extraction |
| `SERVICENOW_INSTANCE_URL`, `SERVICENOW_USERNAME`, `SERVICENOW_PASSWORD` | none | all three switch tickets from the mock to ServiceNow |
| `COUNTERSIGN_SERVICENOW_TABLE` | `incident` | the ServiceNow table tickets are filed in |
| `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `GRAPH_MAILBOX` | none | all four switch mail from the mock to Microsoft Graph |

Setting only some of a service's variables is an error, not a quiet
fallback to the mock, so no one believes tickets are being filed when they
are not. `docs/connectors.md` gives the permissions each live service needs.

**The live connectors and the Claude extractor have never been run against
a live system or the live API.** They are tested against emulators and a
stubbed client. Try them on a test tenant, a developer instance and a
throwaway mailbox before anything real.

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

**Known gap: there is no command yet to add a principal, issue a new key,
revoke a key or deactivate a principal after `init`.** The operations exist
and are tested (`create_principal`, `issue_key`, `revoke_key` and
`deactivate_principal` in `operations.py`, admin only), but nothing on the
command line or the dashboard calls them. Until there is, `init
--with-demo-principals` is the only way to get the four working principals,
and replacing a leaked key means starting a new database.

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
python -m countersign web                     # http://127.0.0.1:8000/
python -m countersign web --port 8080
```

**The MCP server** is not started by hand. A model's host, such as Claude
Code, launches `python -m countersign mcp` with
`COUNTERSIGN_ASSISTANT_API_KEY` set; `docs/mcp.md` shows how.

To see it all working without any outside system, `python -m countersign
demo` runs the agent once over twelve synthetic emails and fills the queue.

## Logs and monitoring

- **Logs** are JSON lines on stderr, one object per event. Every secret
  that is set (the two Countersign keys, the Anthropic key, the ServiceNow
  password and the Graph client secret) is stripped from any line it
  appears in (`test_no_credential_reaches_the_log`).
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
refuses to open it (for now with a Python traceback ending in
`SchemaTooNewError`, not a tidy message), so going back to an older version of the code means
restoring the backup taken before the upgrade.

## Before trusting it with real data

- [ ] Keys stored in a password manager, and `.env` files, if used, kept
      out of version control.
- [ ] The machine's firewall leaves the dashboard port closed to the
      network, as the code already only listens on `127.0.0.1`.
- [ ] Each live connector tried against a test system first.
- [ ] A backup taken and restored once, to prove it works.
- [ ] Someone named to watch for `unknown` outcomes and settle them.
