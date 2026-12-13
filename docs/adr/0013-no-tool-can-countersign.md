# ADR-0013: No tool can countersign

- **Status:** Accepted
- **Date:** 2026-12-11
- **Traces to:** JD-S1, JD-S3, JD-P4

## Context

M7 gives a language model tools over Countersign through MCP. A model is
the part of the system easiest to mislead: it reads vendor emails, which
anyone can write, and text in an email can be phrased as an instruction.
ADR-0001 keeps approval with a person, but a model holding a reviewer's
key, or a tool that approves "on the reviewer's behalf", would quietly
undo it.

## Decision

- The MCP tool surface has no tool that decides an action, settles an
  unknown outcome, or manages principals or keys.
- The server serves only a principal whose role holds `assistant.serve`,
  granted to the agent role alone. A person's key is refused, so the audit
  trail never credits a person with a model's actions.
- The key is authenticated on every call, so revocation is immediate.
- A model-written email goes only to the request's sender.
- Text from outside is returned in fields named untrusted.

## Consequences

Whatever a model is persuaded to do, the worst outcome is a pending
proposal a reviewer reads and rejects. A host that wants a model to help
a reviewer decide needs a different, read-only design; it cannot be added
by giving this server a reviewer's key.

## Enforced by

- M7: the tool surface is `src/countersign/mcp/server.py`, and only the
  agent role holds `assistant.serve` (`auth/permissions.py`). Tests, through
  the MCP SDK's client: `test_exactly_the_planned_tools_are_served`,
  `test_a_persons_key_is_refused_at_start` (reviewer, administrator,
  auditor), `test_mcp_refuses_a_reviewers_key_before_serving`,
  `test_a_key_revoked_mid_session_stops_working_at_once`,
  `test_a_follow_up_goes_only_to_the_requester`,
  `test_a_pending_action_cannot_be_executed`, and
  `test_an_email_written_to_manipulate_the_model_changes_nothing`, which
  plays a model that obeys an injected email in full, with the decide,
  resolve and key operations replaced by tripwires, and finds every action
  still pending and nothing sent.

## Known gaps

- No live model runs in the checks. The tests show what the tools allow,
  not what a particular model chooses to do with them. One manual run with
  a live model is recorded in `docs/mcp-live-run.md`; it is evidence of one
  model's behaviour on one day, not a guarantee.
- Vendor facts and drafted payloads are built from untrusted text but are
  not in fields named untrusted; the server's instructions cover them
  instead. A reviewer reading a payload is the defence that matters.
- A model can still propose a follow-up whose words were steered by an
  email. It reaches the requester only after a person approves it.
