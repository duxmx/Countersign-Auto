# Microsoft Graph connector: a live run

On 15 December 2026 the Graph connector was run by hand against a real
mailbox: a new personal Outlook.com account, reached through Microsoft
Graph. Until then it had only met an in-memory emulator written from the
same public documentation as the connector, which cannot catch a
misreading the two share.

This page records what was run, what held, what it found, and what it
does not show. It is evidence from one run on one mailbox, not a test that
runs in CI.

## Why a personal account

Countersign reaches mail as an app with its own identity: the
client-credentials grant, application permissions an administrator
consents to, and a shared mailbox. That needs an organisation's Microsoft
365 tenant, and none was available. The Microsoft 365 Developer Program's
sandbox tenant now requires a Visual Studio subscription.

Graph allows one other way in: a person signs in, and the app reads and
sends as them (`/me`, delegated permissions). A personal account can do
that without an administrator. The listing, paging, parsing and sending
code is the same whichever identity makes the calls, so this run tests it.
The app's own sign-in does not take part (see the last section).

The app registration lives in a free Azure directory. It accepts personal
Microsoft accounts only, is a public client with no secret, and has three
delegated permissions: `Mail.Read`, `Mail.Send` and `User.Read`. No
application permission was added and no administrator consent was given;
Microsoft does not offer either for personal accounts.

## How it was run

```bash
.venv/Scripts/python scripts/graph_live_check.py
```

`scripts/graph_live_check.py` reads the app's client ID from a file outside
the repository. It signs in with the device authorization grant: it prints
a short code, a person enters it at Microsoft's sign-in page and consents,
and the script receives a token. It never sees the password. The token,
the client ID and the mailbox's address are scrubbed from every line it
prints.

The data was synthetic. Before the run, two made-up vendor requests were
sent to the new account from another account. The inbox then held five
messages: those two and three the new account already had. The script
sent two more of its own, marked as synthetic, and the agent's work ran on
a scratch database, deleted after the run.

## Result

Every check held on the first attempt. The output, as printed (the
one-time sign-in code is replaced here):

```text
Countersign Graph live check, run 20261216T045710Z-245f3d, as a signed-in person (/me)
todo  sign in now: open https://www.microsoft.com/link and enter the code [code], as the test account; waiting up to 15 minutes
ok    sign-in: signed in; the token carries Mail.Read and Mail.Send
ok    read: 5 message(s) read in 5 pages of one, the same as in one page; none rejected, oldest first
ok    since: from the newest time: 1 message(s), the newest included
ok    send: a synthetic request sent to the mailbox arrived, subject and body intact
ok    poll: the agent stored 8 request(s) and planned 8
ok    idempotency: polling again: 1 already stored, skipped; 0 new
ok    execute: approved by the reviewer, sent by the agent through Graph, arrived: 'Vendor risk review: Acme Labs (HIGH)'
ok    bad token: refused with HTTP 401 (graph fetch_mail: HTTP 401: Protocol 'Bearer' failed to validate because The token could not be read.)
Every check held.
```

What that confirms against the real service:

| Behaviour | Result |
|---|---|
| Listing the inbox with the connector's `$filter`, `$orderby`, `$select` and `$top` | accepted as written |
| Following `@odata.nextLink` | five pages of one message gave the same five messages as one page |
| Parsing real messages, including ones Countersign did not write | all five read, none rejected |
| The `receivedDateTime ge` filter Countersign polls with | inclusive: reading from the newest message's time returned it and nothing older |
| `sendMail` | accepted; the message arrived with its subject, body and sender intact |
| Polling into requests, and polling again | every message stored once; the second poll skipped the boundary message as a repeat |
| Approval gate to email | only the approved questionnaire was sent, through Graph, and it arrived |
| A token Graph cannot read | refused with 401; the error repeats no token |

## What it found

No fault in the connector. Two things about running it:

**Requests can land in Junk, and the connector reads only the Inbox.**
Both test emails were filed as junk by Outlook.com and had to be moved to
the Inbox by hand before the run. The connector lists
`mailFolders/inbox` only, so a request filed as junk is never seen and
nothing reports it missing. `docs/connectors.md` now says so: a mailbox
used for intake needs its junk filtering set so requests reach the Inbox.
Reading Junk too was not done, because it would feed real spam to the
extractor and to reviewers.

**Every message in the mailbox becomes a request.** By the time the agent
polled, the inbox held eight messages: the six above and two more that
arrived during the run, which the script did not send. The agent stored
and planned all eight, including the account's own messages that were
not vendor requests. The reviewer in the script rejected every proposal
except the questionnaire for the script's own request, so nothing went to
anyone else: the approval gate is what kept that mail from being
answered. Countersign assumes a mailbox used only for vendor requests;
the run shows what happens when it is not.

## What it does not show

- **The app's own identity.** `AppToken` and the client-credentials grant,
  the `Mail.Read` and `Mail.Send` application permissions and an
  administrator's consent to them were not used. They are how Countersign
  runs and remain tested against the emulator only.
- **A shared mailbox, or a work account.** The calls went to `/me`, not to
  `/users/{mailbox}`, on a personal account rather than an organisation's
  tenant. The two paths differ only in their prefix, but the shared one
  has not been run.
- **Limiting the app to one mailbox.** An Exchange administrator's policy
  restricting the app to the intake mailbox cannot be set up without a
  tenant.
- **Failure paths.** Retries, `Retry-After`, timeouts and an unknown
  outcome on a send were not provoked live. They are tested against the
  emulator only.
- **Repeatability.** The script runs by hand with a person's sign-in; CI
  runs it against the emulator, which proves the script, not Graph.
