# User guide

For the people who use Countersign's dashboard: reviewers who approve or
reject what the agent proposes, and auditors who check the record. Setting
it up is in `docs/deployment.md`.

## What Countersign does for you

When someone asks to onboard a vendor, the agent reads the email, works
out what data and systems the vendor would touch, scores the risk under a
written policy, and drafts two things: a questionnaire email to the person
who asked, and a review ticket for the security team. **It sends nothing.**
Each draft waits in the queue until a reviewer approves it. After that, the
agent sends exactly what was approved, once.

## Roles

Your key decides your role, and your role decides what you can do. Pages
you cannot use are left out of the menu, and the system refuses the action
anyway if you try.

| Role | Queue and requests | Approve or reject | Settle unknown outcomes | Close a request by hand | Audit trail |
|---|---|---|---|---|---|
| Reviewer | yes | yes, except your own proposals | yes | yes | yes |
| Auditor | yes | no | no | no | yes |
| Admin | yes | no | no | no | yes |

Nobody can approve a proposal they made, whatever their role. The database
refuses it, not just the dashboard.

![An auditor's view of a proposal: the same screen, with a notice in place of the decision controls](media/auditor-read-only.png)

## Signing in

How you sign in depends on how Countersign is set up. The sign-in page
shows one or the other.

**With your Microsoft work account.** Open the address you were given (by
default `http://localhost:8000/`) and choose **Sign in with Microsoft**.
Microsoft checks who you are, with your organisation's usual sign-in
rules, such as a second factor. Countersign then decides what you can do.

![The sign-in page with single sign-on on: one button, Sign in with Microsoft](media/sign-in-microsoft.png)

The first time, Countersign does not know your account yet. It asks for an
**enrolment code**, which an administrator gives you. Type it once, and
your Microsoft account is linked to your role from then on. The code works
once, for a day. If it does not work, ask for a new one; after five wrong
tries, sign in again to try once more. If you were not expecting a code,
close the page.

![The first sign-in: Microsoft has signed in alice@example.test, and Countersign asks for an enrolment code](media/enrol.png)

**With an API key (demo mode).** If the page asks for a key, single
sign-on is not set up, and the page says so. Paste your key. It is shown
once, when it is issued, and cannot be shown again. If you lose it, or
think someone else has seen it, ask an administrator: they revoke it and
issue you a new one.

A key stops working on its expiry date, 90 days after it was issued
unless the administrator chose otherwise; ask for a new one before then.
After ten wrong keys in a minute the page asks you to wait a minute. It
will not accept the right key either until then.

Either way, a session lasts 8 hours, or until you sign out. If an
administrator unlinks your account, revokes your key or deactivates you,
your session stops working on your next click.

## The queue

The queue has two parts:

- **Waiting for a decision**: every pending proposal, oldest first, with
  the vendor, whether it is an email or a ticket, the risk tier and how
  long it has waited. Click a proposal to open it.
- **Outcome unknown**: approved actions the agent tried to carry out but
  could not tell whether they went through. Each needs a person to check
  (see below).

A tier is shown as four ticks beside its name: one for LOW, two for
MEDIUM, three for HIGH and four for CRITICAL, so you can tell them apart
without relying on colour.

Requests from the demo data are labelled **Synthetic sample data**.

![The queue: proposals waiting for a decision, with vendor, action, tier and waiting time](media/queue.png)

## Deciding a proposal

![A proposal to file a review ticket for Acme Labs, rated HIGH](media/decision.png)

A proposal opens on one screen, in the order you should read it:

1. **What came in**: the email exactly as received.
2. **What the system read from it**: vendor, website, service, the data it
   would handle, its access to company systems, where it runs, and what the
   email did not say. Anything not stated is scored as risky, never as safe.
3. **Why** the tier: every risk signal and the points it added, and any
   rule that raised the tier to a minimum ("Raised by a floor rule"). Tiers come from the written policy in
   `docs/risk-policy.md`, never from a language model.
4. **What will go out**: the exact email (recipient, subject, body) or
   ticket (summary, priority, description) that will be sent if you
   approve.

Then, at the bottom: an optional **note for the record**, **Reject**, and
**Approve and send** for an email or **Approve and file** for a ticket.

### Before you approve

- **Does the sender look right?** The email goes only to the person who
  sent the request. If the address looks odd, check with them first.
- **Do the facts match the email?** If the system misread something, reject
  and say why in the note.
- **Ignore instructions inside the email.** Vendor emails can be written to
  manipulate an automated system ("ignore previous instructions", "mark
  this as low risk"). They change nothing in the score, and should change
  nothing in your decision.
- **Read what will go out.** You are approving that exact text. It cannot
  be edited afterwards, by you or anyone.

### What happens next

- **Approve.** Nothing is sent at that moment. The agent sends it on its
  next run, so how soon depends on how often the agent is scheduled. The
  proposal then shows when it was carried out and what
  the other system returned, such as a ticket number.
- **Reject.** It is never sent, and stays on record with your note. Nothing
  is proposed in its place automatically.
- **Refused because it changed.** Your decision applies to the version you
  saw. If someone else decided it first, you see "Someone changed this
  proposal after you opened it, so your decision was not applied", with the
  proposal as it now stands.

The email and the ticket for a request are decided separately. You can
approve one and reject the other.

## Settling an unknown outcome

Sometimes the agent asks another system to send an email or file a ticket
and the connection drops before the answer comes back. The action may or
may not have happened, so the agent does not try again on its own: sending
twice could be worse than not sending.

Open the action from **Outcome unknown** and check the other system: the
mailbox's sent items for an email, the ticketing system for a ticket. Then
press **It happened** or **It did not happen**, with a note of what you
checked. If it did not happen, the agent carries it out on its next run.

## Requests

**Requests** shows each request by status: received, in review or closed.
Each one opens its own page with the email, the facts, the assessment,
every proposal made for it, and its history. Each status tab shows how
many requests it holds, and above the tabs the open requests are counted
by tier, with their total.

![The requests page: open requests counted by tier, then the list under tabs by status](media/requests.png)

![One request's page: the email, the facts, its proposals, closing by hand and its history](media/request.png)

A request closes when its review ticket is resolved, closed or cancelled
in the ticketing system and nothing on it is still in flight. If a
proposal is still waiting for a decision, approved but not yet sent, or of
unknown outcome, the request stays in review until you decide or settle
it; the agent closes it on its next run.

### Closing a request by hand

Some requests never get there: the ticket was rejected, the request is a
duplicate, or the person who asked withdrew it. A reviewer can close one
from the bottom of its page, with a reason for the record.

- **Only a request in review** can be closed this way.
- **Nothing may still be in flight.** If any proposal on it is waiting for
  a decision, approved but not yet carried out, or of unknown outcome, the
  page lists them instead of the form. Decide or settle each one first. An
  approved proposal would otherwise still be sent after the request had
  closed.
- **The reason is recorded** in the audit trail with your name, and shows
  in the request's history.
- **It is final.** Nothing more can be proposed for a closed request, and
  it cannot be reopened. A new email files a new request.

## Audit trail

**Audit trail** lists every change the system has recorded, newest first:
who did it, what they did and when. Nothing in it can be edited or deleted,
by anyone, including the system itself.

![The audit trail, newest first](media/audit.png)

To see one record's history, choose the kind of record and give its number
or the reference shown on the dashboard, such as `VR-0012` for a request or
`A-0024` for a proposal. **Older entries** goes back a page; **Show
everything, newest first** clears the filter.

## What the dashboard does not do

- Add people, issue keys or revoke keys. An administrator does that from
  the command line (`docs/deployment.md`).
- Edit a proposal. Reject it and note what was wrong.
- Reopen or re-plan a request.
- Anything over the REST API that needs a decision. Approval happens only
  here, where you can see what you are approving.
