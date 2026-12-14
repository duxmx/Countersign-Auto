# M11: Closing a request by hand - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-S3, JD-R3, JD-P4
- **Related ADRs:** ADR-0003, ADR-0004, ADR-0012, ADR-0016, ADR-0018 (new)

## Problem

A request closes only when its review ticket is resolved, closed or
cancelled in the ticketing system (M6-REQ-06). A request whose ticket was
rejected, or one that turns out to be a duplicate, spam or withdrawn, stays
in review for good. It inflates the dashboard's counts and the monitoring
endpoint, and there is nothing a person can do about it.

Closing by hand has to be safe against the rest of the workflow. The agent
carries out every approved action whatever its request's status, so
closing a request with an approved action on it would not stop that action
being sent. And nothing today refuses a new proposal for a closed request,
so a model's follow-up email (M7) could be proposed, approved and sent
after the request was closed.

## Requirements

### M11-REQ-01: Who can close

- **M11-REQ-01a** Closing by hand needs a new permission,
  `request.close`, granted to the reviewer role only: a person who
  already decides proposals.
- **M11-REQ-01b** It is offered on the dashboard only. The REST API and
  the MCP server gain nothing (ADR-0016, ADR-0013).

### M11-REQ-02: When a request can be closed (ADR-0018)

- **M11-REQ-02a** Only a request in review can be closed by hand. A
  received request is about to be planned; a closed one is closed.
- **M11-REQ-02b** A request with any proposal that is pending, approved,
  being carried out, or of unknown outcome cannot be closed. The refusal
  names each one, so the reviewer can decide or settle it first.
- **M11-REQ-02c** The check and the close are one transaction, so an
  approval committed at the same moment cannot slip past it.
- **M11-REQ-02d** The close is version-checked against the request the
  reviewer saw (ADR-0003).

### M11-REQ-03: A reason is recorded

- **M11-REQ-03a** Closing needs a reason, 1 to 2000 characters after
  trimming.
- **M11-REQ-03b** The audit entry records who closed it, that it was by
  hand, and the reason, and the request's history on the dashboard shows
  it.

### M11-REQ-04: Nothing new for a closed request

- **M11-REQ-04a** A proposal for a closed request is refused, on every
  entry point, however the request was closed.

### M11-REQ-05: The dashboard

- **M11-REQ-05a** A request in review shows a close form, with a required
  reason, to a principal holding `request.close`. If open proposals block
  it, the page lists them instead of the form.
- **M11-REQ-05b** The form is protected like the decision form (CSRF,
  origin, the version shown); a stale version is refused and changes
  nothing.

### M11-REQ-06: Documentation

- **M11-REQ-06a** `docs/user-guide.md`, `docs/architecture.md`, ADR-0018,
  the README and `docs/traceability.md` are updated.

## Out of scope

- Reopening a closed request. A new email files a new request.
- Closing on the agent's own judgement.
- Rejecting the open proposals automatically as part of closing: each
  decision stays an explicit one on the proposal's own screen.
