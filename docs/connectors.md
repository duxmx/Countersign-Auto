# Connectors

Countersign reads vendor requests from a mailbox and opens tickets in a
service-management tool. Each has an in-memory mock and a live connector.
This page says how each is chosen, what the live ones need, and how they
behave when the other system fails.

The live connectors are tested against in-memory emulators
(`tests/fakes/`) written from the public API documentation. The tests check
every request's method, path, authentication and body, and drive every
failure path, but an emulator written from the same documentation shares
any misreading of it.

**ServiceNow has been run against a real instance** (a developer
instance on the Brazil release, by hand, three times on its own and once
behind the MCP server; `docs/servicenow-live-run.md`, `docs/mcp-live-run.md`):
filing, field storage, the key lookup, reading state and the full approval
run held. Its failure paths have been run only against the emulator.
**Microsoft Graph has been run once against a real mailbox**, a personal
Outlook.com account, by a signed-in person (`docs/graph-live-run.md`):
listing, paging, parsing, the polling filter, sending and the full approval
run held. The app's own sign-in, its application permissions and a shared
mailbox, which is how Countersign runs, have not been run live; treat them
as unproven until they have.

## Choosing mock or live

Each service is chosen on its own:

| Variables set | Result |
|---|---|
| none | the mock |
| all of them | the live connector |
| some | refuses to start, naming the missing variables (never their values) |

A half-configured service is an error rather than a quiet fallback, so
nobody believes tickets are being opened when they are not. Every variable
below is listed in `CREDENTIAL_ENV_VARS`, which the test suite clears before
every test (ADR-0006).

## Tickets: ServiceNow

| Variable | Meaning |
|---|---|
| `SERVICENOW_INSTANCE_URL` | e.g. `https://example.service-now.com`; must be `https` |
| `SERVICENOW_USERNAME` | an integration user |
| `SERVICENOW_PASSWORD` | its password (basic authentication) |
| `COUNTERSIGN_SERVICENOW_TABLE` | optional; defaults to `incident` |
| `COUNTERSIGN_SERVICENOW_PRIORITIES` | optional; the urgency and impact each priority is filed with, such as `high=1/2,low=3/3` |

The user needs create and read access on the table. Each ticket carries the
approving action's key in `correlation_id`, and the connector searches on
that field, so the user must be able to query it. It also reads `sys_user`
to choose the incident's caller. The `itil` role was enough for all of this
on the instance it was run against.

Some instances refuse basic authentication for every user until it is
allowed per user: the live run's new developer instance answered 401 "User
is not authenticated" to correct credentials, `admin` included. To allow
it, an administrator elevated to `security_admin` adds the integration user
to Basic Auth Exceptions (`sys_user_basic_auth_exception`) with the decision
"Maintain current login - Basic Auth API and UI", then runs **Execute
decision**, which grants `snc_basic_auth_api_access`.

ServiceNow works out an incident's priority from its urgency and impact,
each 1 (high) to 3 (low). Countersign files a high-priority review (the
high and critical risk tiers) as urgency 2 and impact 2, medium as 3 and 2,
and low as 3 and 3. On the live run's instance, urgency 1 and impact 1 made
a vendor review Priority 1 - Critical with a one-hour resolution SLA, the
priority of an outage, so nothing is filed that high by default. A team
whose scale differs sets `COUNTERSIGN_SERVICENOW_PRIORITIES` as
`priority=urgency/impact` pairs; a value that does not fit stops startup.
The priority each pair produces depends on the instance's own lookup rules.

Every incident gets a caller, because ServiceNow's incident form will not
resolve one without it. The caller is the requester, the sender of the
email, when exactly one active ServiceNow user has that address; otherwise
it is the integration user. An address that could change the search (with
`^`, `=` or a space in it) is not searched for. Another table is given no
caller, since `caller_id` is an incident field. Both choices have been seen
on a live instance: the integration user in the second live run, and the
requester, matched by email, in the third.

### Checking against a real instance

`scripts/servicenow_live_check.py` runs the connector against a real
instance, such as a free developer instance, in one command:

```bash
.venv/Scripts/python scripts/servicenow_live_check.py
```

It reads the three variables above from `~/.countersign/servicenow.env`, a
file outside the repository (or `--env-file`), and never takes them as
arguments or prints them. It checks, stopping at the first failure:

1. the instance answers the Table API with the credentials;
2. an incident filed under a key unique to the run keeps every field sent
   (the real API drops a field it does not know, where the emulator refuses
   it), filing again with the key returns the same incident, and a resolved
   incident reads as resolved;
3. on a scratch database of synthetic data, deleted after, the agent plans a
   request, a reviewer approves the ticket and rejects the email, the agent
   files the ticket, the script resolves it, and the agent's next run closes
   the request;
4. a wrong password is refused, and the error does not repeat it.

The script resolves incidents itself with `PATCH`, which the connector never
does, and leaves two resolved incidents marked as synthetic. A data policy
needs a resolution code to resolve; it sends `Solution provided`, and
`--close-code` changes it for a release that names them differently. An
integration user with only `itil` may not be able to set that code at all:
on the live run the write returned 200 and left it empty. Then run with
`--resolve-by-hand`, and the script names each incident and waits up to 15
minutes for a person to resolve it.

Its tests (`tests/test_servicenow_live_check.py`) run it against the
emulator, which proves the script, not the connector. It has been run
three times against a real instance; `docs/servicenow-live-run.md` has the
output.

## Mail: Microsoft Graph

| Variable | Meaning |
|---|---|
| `GRAPH_TENANT_ID` | the Entra ID tenant |
| `GRAPH_CLIENT_ID` | the app registration's client ID |
| `GRAPH_CLIENT_SECRET` | a client secret for that app |
| `GRAPH_MAILBOX` | the shared mailbox requests arrive in |

The app signs in as itself (client-credentials grant) and needs the
`Mail.Read` and `Mail.Send` application permissions, with administrator
consent. Those permissions cover every mailbox in the tenant by default, so
an Exchange administrator should limit the app to the one mailbox.

The connector reads the mailbox's Inbox folder only. A request the mailbox
files as junk is never read, and nothing reports it missing, so set the
mailbox's junk filtering so that requests reach the Inbox. In the live run
both test requests were first filed as junk (`docs/graph-live-run.md`).
Every message in the Inbox becomes a request, so the mailbox should be used
for vendor requests only.

### Checking against a real mailbox

`scripts/graph_live_check.py` runs the connector against a real mailbox
without an organisation's tenant: a person signs in to a personal
Outlook.com account with a device code, and the connector reads and sends
as them (`/me`). It needs an app registration that accepts personal
accounts, is a public client with no secret, and has the delegated
`Mail.Read`, `Mail.Send` and `User.Read` permissions; its client ID goes in
`~/.countersign/graph.env`, outside the repository. The inbox must hold at
least one message. The script sends only to the mailbox itself, and the
token, client ID and address never appear in its output.

Its tests (`tests/test_graph_live_check.py`) run it against the emulator,
which proves the script, not Graph. It has been run once against a real
mailbox; `docs/graph-live-run.md` has the output.

## When the other system fails

Every live call goes through one helper (`connectors/http.py`) that applies
ADR-0011: whether a failure is retried depends on whether the call changes
something.

| Failure | Reading | Sending mail, opening a ticket |
|---|---|---|
| connection never opened | retried | retried |
| 429 or 503 | retried, honouring `Retry-After` | retried, honouring `Retry-After` |
| timeout after sending, other 5xx | retried | **not retried**: `OutcomeUnknown` |
| other 4xx | fails at once | fails at once |

Retries back off exponentially with jitter: four attempts, with at most
3.5 seconds of computed waiting between them. A server's `Retry-After`
replaces the computed wait; one longer than thirty seconds ends the
attempts at once, and the error carries the wait.

After an unknown outcome on a ticket, the connector searches for the key
and files again only if no ticket is there. `sendMail` cannot be searched,
so an unknown outcome on mail goes back to a person instead of risking a
second email to a vendor.

## Polling

`operations.poll_inbox` fetches mail received since the newest stored
request, inclusive, and ingests each message once, keyed on its internet
message ID (ADR-0002). Asking again for the boundary message costs a
repeat, which is counted, not a duplicate. A message that cannot be read,
for example one with no sender, is logged at error level and returned in
the result, and the rest of the batch continues.

## Logging

`logs.configure_logging` writes one JSON object per line. Every external
call logs its service, operation, attempt, status, outcome and duration.
URLs, headers and bodies are never logged. Fields named like secrets are
redacted, and `Settings.secret_values()` can be passed in so a secret that
slips into a message is replaced as well.
