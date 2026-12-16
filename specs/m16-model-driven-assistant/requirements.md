# M16: A model-driven assistant on an agent framework - Requirements

- **Status:** Shipped
- **Traces to:** JD-P2, JD-S1, JD-S2, JD-S3
- **Related ADRs:** ADR-0001, ADR-0006, ADR-0013, ADR-0024 (new)

## Problem

Countersign has two ways to work a request. The scheduled agent is a
fixed sequence in code: it never chooses what to do next. The MCP server
gives a model the same work as tools, but something else has to host the
model; so far that was Claude Code, started by hand (`docs/mcp-live-run.md`).
Nothing in this repository runs a model in a loop of its own, and
`docs/traceability.md` says so: "No agent framework is used."

The skill asked for is building with an agent framework, not only
exposing tools to one. This milestone adds the missing piece: a command
that runs a model against Countersign's own tools, on the Claude Agent
SDK, inside the same gate as everything else.

The risk of an agent framework is what it brings with it. The SDK is
Claude Code as a library, and by default its model can read and write
files and run shell commands. None of that may reach a process that
holds a Countersign key.

## Requirements

### M16-REQ-01: One command runs a model against the tools

- **M16-REQ-01a** `python -m countersign assistant` starts a session of
  the Claude Agent SDK whose only MCP server is this installation's own
  (`python -m countersign mcp`), on the same database, under the
  assistant's key.
- **M16-REQ-01b** With no task given, the model is asked to work the
  inbox: check it, assess and plan what is new, carry out what a person
  has approved, track tickets, and report. `--task` gives another task.
- **M16-REQ-01c** Without the assistant's key, without an Anthropic API
  key, or without the SDK installed, the command says which is missing
  and exits 2, having started nothing.

### M16-REQ-02: The model has Countersign's tools and nothing else

- **M16-REQ-02a** The session has no built-in tool: no file access, no
  shell, no web.
- **M16-REQ-02b** It loads no settings, MCP servers, skills or plugins
  from the machine it runs on. Only what the command passes exists.
- **M16-REQ-02c** Any tool call that is not one of Countersign's is
  denied without asking anyone.
- **M16-REQ-02d** The session reports which tools the model was given.
  If any is not Countersign's, the run is reported as failed and exits 1,
  whatever else happened.
- **M16-REQ-02e** The system prompt is Countersign's own, not the SDK's
  coding-assistant preset.

### M16-REQ-03: The run is bounded

- **M16-REQ-03a** It stops after a number of turns (40 unless
  `--max-turns` says otherwise) and at a cost estimate (0.50 USD unless
  `--max-cost` says otherwise).
- **M16-REQ-03b** The model is `claude-haiku-5-5` unless `--model` or
  `COUNTERSIGN_ASSISTANT_MODEL` says otherwise.

### M16-REQ-04: The tools do not call a model by surprise

- **M16-REQ-04a** The MCP server the command starts extracts with the
  rules, even though an Anthropic API key is in the environment for the
  session. Otherwise each assessment would make a second, unannounced
  model call on the extractor's own default model.

### M16-REQ-05: What the model did is visible

- **M16-REQ-05a** Each tool call is logged with its name and the request
  or action it names, never the rest of its arguments.
- **M16-REQ-05b** The command prints the model's final report, the
  number of turns and the cost estimate, and exits 0 for a finished run
  and 1 for one that ended in an error or hit a bound.
- **M16-REQ-05c** No key reaches the log or the output.

### M16-REQ-06: The gate is unchanged

- **M16-REQ-06a** The assistant can do only what the MCP server lets a
  model do. It gains no way to approve, reject or settle (ADR-0013), and
  the audit log records its work under the assistant principal.

### M16-REQ-07: Tested without a model, and honest about it

- **M16-REQ-07a** The suite runs no model. It drives the command with a
  scripted stand-in for the SDK's `query`, yielding the SDK's own message
  classes, and checks the options the command would pass.
- **M16-REQ-07b** A test checks that every option the command sets is a
  real field of the installed SDK, so a renamed option fails the suite.
- **M16-REQ-07c** A check that costs nothing confirms, against the real
  SDK with an invalid API key, that the session is given no built-in
  tools and is given Countersign's.
- **M16-REQ-07d** The docs say whether a live run has been made, and
  until one has, say that it has not.

### M16-REQ-08: Documentation

- **M16-REQ-08a** ADR-0024, `docs/mcp.md`, `docs/architecture.md`,
  `docs/deployment.md`, the README and `docs/traceability.md` are updated.

## Out of scope

- Replacing the scheduled agent. It stays the default: it needs no model
  and no credential (ADR-0006).
- Letting the model decide, in any form.
- Running on a schedule, or keeping a conversation between runs.
- Subagents, hooks and the SDK's other features.

## Invariants touched

- **ADR-0001 and ADR-0013:** the assistant acts through the MCP server
  under an agent-role key, so it cannot approve its own proposals or
  anyone else's.
- **ADR-0005:** tiering stays policy. The model calls `assess_request`;
  it does not set a tier.
- **ADR-0006:** the SDK is an optional dependency. Nothing else imports
  it, and the system runs and is tested without it and without a key.
- **ADR-0008:** extraction inside the tools is unchanged, and the
  grounding check with it.
