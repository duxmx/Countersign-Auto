# ServiceNow connector: a live run

On 14 December 2026 I ran the ServiceNow connector by hand against a real
ServiceNow instance: my free personal developer instance on the Brazil
release. Until then it had only met an in-memory emulator written
from the same public documentation as the connector, which cannot catch a
misreading the two share.

This page records what I ran, what held, what did not, and what it found.
I record two more runs on 15 December, after fixing what the first one
found, at the end. It is evidence from three runs on one instance,
not a test that runs in CI.

## How I ran it

```bash
.venv/Scripts/python scripts/servicenow_live_check.py --resolve-by-hand
```

`scripts/servicenow_live_check.py` reads the instance URL, username and
password from a file outside the repository and never prints them. It
masks the instance number in its output and scrubs the password from every
line. The data was synthetic: an incident with a made-up summary, and a
scratch database seeded from the demo's first sample email, deleted after
the run.

I ran the connector as a dedicated integration user I created,
`countersign.integration`, with the `itil` role and no administrator
rights.

## Result

Every check held. The output, as printed (the instance number is masked by
the script):

```text
Countersign ServiceNow live check, run 20261214T144901Z-c7b111
ok    sign-in: devxxxxxx.service-now.com answered the Table API
ok    file: INC0010003 filed, read as new
ok    fields: all 6 fields kept; priority set by the instance: 4
ok    idempotency: filing again returned INC0010003; one incident carries the key
todo  resolve INC0010003 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    read state: INC0010003 finished; the connector read resolved
ok    plan: request 1 planned; ticket proposal 2 pending
ok    execute: approved by the reviewer, filed by the agent as INC0010004
todo  resolve INC0010004 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    track: INC0010004 resolved in ServiceNow; the agent closed request 1 (audit: ticket INC0010004, resolved)
ok    tidy: INC0010004 no longer carries countersign-action-2, so the next run can file afresh
ok    wrong password: refused with HTTP 401 (servicenow check_sign_in: HTTP 401: User is not authenticated: Required to provide Auth information)
Every check held.
```

What that confirms against a real instance:

| Behaviour | Result |
|---|---|
| Basic authentication to the Table API | works, once the instance allows it for the user (see below) |
| Create with `short_description`, `description`, `urgency`, `impact`, `correlation_id`, `correlation_display` | every field kept as sent; none silently dropped |
| Countersign's low priority (urgency 3, impact 3) | the instance set priority 4 |
| Search by `correlation_id` before filing | a second create with the same key returned the same incident, and only one existed |
| Reading `state` and mapping it | a resolved incident (state 6) read as resolved |
| Approval gate to ticket | a reviewer's approval let the agent file the ticket; nothing was filed before it |
| Tracking | the agent's next run read the resolved ticket and closed the request, with the ticket in the audit entry |
| A wrong password | refused with 401; the error repeats no password |

## What it found

**Basic authentication was restricted by default.** A new instance refused
basic authentication for every user, `admin` included, with 401 "User is
not authenticated", even with the right password. To allow it, I added an
entry for the integration user in Basic Auth Exceptions
(`sys_user_basic_auth_exception`) under the elevated `security_admin`
role, and ran that entry's decision, which grants
`snc_basic_auth_api_access`. `docs/connectors.md` now says so.

**ServiceNow's reason for a refusal was dropped.** A refused write answers
with the message "Operation Failed" and puts the reason in `detail`. The
connector kept only the message, which hid why a resolve failed. I fixed it
in the same change: errors now carry both, still capped at 200 characters.

**The integration user cannot set the resolution code.** With only `itil`,
a write to `close_code` returned 200 and left the field empty, and a data
policy then refused every resolve as missing it. The connector never
resolves a ticket, so this did not touch it, but the check script did. I
gave the script `--resolve-by-hand`, which waits for me to resolve each
incident, rather than give the integration user more rights than
Countersign needs.

**Incidents filed through the API had no caller.** To resolve one in the
ServiceNow form, I had to set the Caller field first, which the form
makes mandatory. I fixed it after the run: the connector now sets the
requester as caller when ServiceNow knows exactly one active user with
their address, and the integration user otherwise. Confirmed by the second
run below.

**A high-tier review became a Priority 1 incident.** Countersign files a
high-tier vendor as urgency 1 and impact 1, which this instance turned into
Priority 1 - Critical and a one-hour resolution SLA. A low-tier one
(urgency 3, impact 3) became Priority 4. I changed it after the run: high is now
filed as urgency 2 and impact 2 by default, and a team can set its own
levels with `COUNTERSIGN_SERVICENOW_PRIORITIES`. Confirmed by the second
run below.

**The ticket key repeated across databases.** I found this while writing
the script, before the run: the key was `countersign-action-<id>`, unique
only within one database, so the script had to rename each run's key after
it. I have fixed it since: keys carry a random id made once per database
(ADR-0011).

## What it does not show

- **Failure paths.** I did not provoke retries, `Retry-After`, an unknown
  outcome and the lookup after it, or timeouts live. They are tested
  against the emulator only.
- **Other releases and tables.** One instance, one release, the `incident`
  table only.
- **Mail.** I had not run the Microsoft Graph connector live at the time;
  I have since, against a personal mailbox (`docs/graph-live-run.md`).
- **Repeatability.** I run the script by hand with credentials; CI runs it
  against the emulator, which proves the script, not ServiceNow.

Two earlier attempts on the same day filed INC0010001 and INC0010002
before I understood the resolve problem. I left them open on the instance,
and they played no part in the result above.

## Second run: the caller and the priority

On 15 December 2026 I ran the same command again on the same instance,
after giving the connector a caller and a lower default priority. A run I
attempted before it stopped when my laptop lost the instance during the
wait; the script now keeps waiting through a dropped connection.

```text
Countersign ServiceNow live check, run 20261215T030829Z-5a51f1
ok    sign-in: devxxxxxx.service-now.com answered the Table API
ok    file: INC0010006 filed, read as new
ok    fields: all 6 fields kept, and a caller set; priority set by the instance: 4
ok    idempotency: filing again returned INC0010006; one incident carries the key
todo  resolve INC0010006 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    read state: INC0010006 finished; the connector read resolved
ok    plan: request 1 planned; ticket proposal 2 pending
ok    execute: approved by the reviewer, filed by the agent as INC0010007
todo  resolve INC0010007 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    track: INC0010007 resolved in ServiceNow; the agent closed request 1 (audit: ticket INC0010007, resolved)
ok    tidy: INC0010007 no longer carries countersign-action-2, so the next run can file afresh
ok    wrong password: refused with HTTP 401 (servicenow check_sign_in: HTTP 401: User is not authenticated: Required to provide Auth information)
Every check held.
```

The high-tier review, read back from the instance before it was resolved:

| | First run (INC0010004) | Second run (INC0010007) |
|---|---|---|
| Urgency and impact | 1 and 1 | 2 and 2 |
| Priority | 1 - Critical, with a one-hour SLA | 3 - Moderate |
| Caller | empty | Countersign Integration |

Both incidents in this run had the integration user as caller: the check
incident has no requester, and the sample's requester is not a user on
this instance. I left INC0010005, from the interrupted attempt, open at
the time.

## Third run: the requester as caller, and the new key

Later on 15 December, after I added a test user with the sample
requester's address (`j.rivera@pharma.example`, a reserved domain that
receives no mail) to the instance, I ran the same command again. By then ticket keys
carried a random id per database (ADR-0011), so the run needed no step to
rename its key afterwards, and the script now reads back each full-run
incident's caller and says which choice it saw.

```text
Countersign ServiceNow live check, run 20261215T042627Z-32d16b
ok    sign-in: devxxxxxx.service-now.com answered the Table API
ok    file: INC0010008 filed, read as new
ok    fields: all 6 fields kept, and a caller set; priority set by the instance: 4
ok    idempotency: filing again returned INC0010008; one incident carries the key
todo  resolve INC0010008 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    read state: INC0010008 finished; the connector read resolved
ok    plan: request 1 planned; ticket proposal 2 pending
ok    execute: approved by the reviewer, filed by the agent as INC0010009
ok    caller: INC0010009's caller is the requester, matched by email
todo  resolve INC0010009 in ServiceNow now (State: Resolved, any resolution code and notes); waiting up to 15 minutes
ok    track: INC0010009 resolved in ServiceNow; the agent closed request 1 (audit: ticket INC0010009, resolved)
ok    wrong password: refused with HTTP 401 (servicenow check_sign_in: HTTP 401: User is not authenticated: Required to provide Auth information)
Every check held.
```

With this run, I have seen both ways the connector picks a caller on a
live instance. I have since resolved every incident the three runs and the
attempts between them filed.
