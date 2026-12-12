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

- Planned in M7: `test_no_tool_can_decide`, start-up refusal of reviewer
  and administrator keys, a revoked key refused mid-session, and an email
  written to manipulate the model that leaves every action pending.

## Known gaps
