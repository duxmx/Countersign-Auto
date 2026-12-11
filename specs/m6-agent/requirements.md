# M6: Agent orchestration and the approval gate - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-S2, JD-S3, JD-R5, JD-R1
- **Related ADRs:** ADR-0001, ADR-0002, ADR-0003, ADR-0011, ADR-0012 (new)

## Problem

Each piece exists on its own: requests arrive from a mailbox (M5), facts are
extracted (M3), risk is assessed and a questionnaire built (M4), and actions
can be proposed and approved (M1, M2). Nothing joins them, and nothing
carries an approved action out to another system. That last step is the one
the project is named for: an action reaches another system only after a
person countersigns it (ADR-0001, rule 3, still planned).

Three things make execution harder than calling a connector:

- **What was approved must be what is sent.** If an action's content could
  change after approval, the countersignature would cover something else.
- **An approval acts at most once.** Two executor runs, or a crash between
  the external call and recording it, must not send a vendor two emails.
- **An unclear outcome goes to a person.** ADR-0011 raises `OutcomeUnknown`
  instead of repeating a change; something has to hold that state and let a
  person settle it.

The posting asks for an assistant that extracts information, generates
questionnaires, coordinates across systems and monitors status (JD-S2),
with every proposed action approved by a person (JD-S3).

## Requirements

### M6-REQ-01: Plan a request

WHEN a received request has been extracted and assessed THE SYSTEM SHALL
propose two actions for review: an email to the requester with the
questionnaire, and a ticket for the security team.

- **M6-REQ-01a** Both are built by code from the assessment and the
  questionnaire, not by a model, and show the tier and its reasons.
- **M6-REQ-01b** The email goes to the request's sender, who owns the
  vendor relationship. Vendor questions and the requester's clarifying
  questions are in separate, labelled sections.
- **M6-REQ-01c** The ticket's priority follows the tier.
- **M6-REQ-01d** Proposing both and moving the request to `in_review` is one
  transaction, so a request is planned once or not at all.

### M6-REQ-02: What is approved is what is executed (ADR-0012)

- **M6-REQ-02a** Every action kind has a validated payload schema, checked
  when proposed and again before execution.
- **M6-REQ-02b** The database refuses any change to an action's kind,
  payload, request or proposer once it exists.
- **M6-REQ-02c** The executor sends the stored payload as it is. Nothing is
  regenerated at execution time.

### M6-REQ-03: The gate (ADR-0001 rule 3)

- **M6-REQ-03a** Only an approved action can be executed; with no approval,
  nothing reaches a connector.
- **M6-REQ-03b** The database allows only the defined status transitions.

### M6-REQ-04: At most once per approval

- **M6-REQ-04a** Before any external call, the executor claims the action
  (approved to executing) with a version-checked write; only one claim can
  win.
- **M6-REQ-04b** The outcome is recorded from the connector's error kind:
  success is `executed` with its result (the ticket number, for example);
  `ConnectorRejected` or an invalid payload is `failed`;
  `ConnectorUnavailable` releases the claim back to `approved` for a later
  run; `OutcomeUnknown` is `unknown`.
- **M6-REQ-04c** A claim left in `executing` longer than a set time, as
  after a crash, becomes `unknown`, never `approved`: the call may have
  happened.

### M6-REQ-05: A person settles an unknown outcome

- **M6-REQ-05a** A reviewer marks an `unknown` action as done (`executed`)
  or not done (`approved`, to run again), with a note.
- **M6-REQ-05b** Every transition is audited with its actor.

### M6-REQ-06: Track status

- **M6-REQ-06a** For each executed ticket, the agent reads the ticket's
  status; when it is resolved, closed or cancelled, the request is closed.
- **M6-REQ-06b** Tracking needs its own permission, held by the agent.

### M6-REQ-07: One run of the agent

- **M6-REQ-07a** `run_once` polls, plans every received request, executes
  every approved action, expires stale claims and tracks tickets, acting as
  the agent principal through the guarded operations.
- **M6-REQ-07b** A failure with one request or action is recorded in the
  run's report and does not stop the rest; a bug in our own code is not
  caught.
- **M6-REQ-07c** Running twice does no harm: no duplicate request,
  proposal, email or ticket.
- **M6-REQ-07d** End to end over the twelve sample emails, plus a
  deliberate resend of one, nothing is sent until a reviewer approves, and
  each approved action is sent once (ADR-0002's planned test).

### M6-REQ-08: An entry point

- **M6-REQ-08a** `python -m countersign init` creates the database and the
  first administrator, and prints its key once.
- **M6-REQ-08b** `python -m countersign agent` runs the agent once or on an
  interval, authenticated by `COUNTERSIGN_AGENT_API_KEY`, with JSON logging
  configured from the settings and every known secret redacted.

## Out of scope

- A model choosing actions. M7 gives a model the same guarded tool surface.
- Approving through a dashboard (M8) or over HTTP (M9). Tests approve as the
  reviewer principal through the operations layer.
- Reading questionnaire answers and re-tiering (later).
- Editing a proposal. A reviewer rejects it; a corrected one is a new
  proposal.

## Invariants touched

- **ADR-0001 rule 3** enforced here (REQ-03).
- **ADR-0002** end-to-end test (REQ-07d).
- **ADR-0003** every new transition is version-checked.
- **ADR-0011** its `OutcomeUnknown` gets a home (REQ-04, REQ-05).
- **ADR-0012** (new) recorded and enforced here (REQ-02, REQ-04).
