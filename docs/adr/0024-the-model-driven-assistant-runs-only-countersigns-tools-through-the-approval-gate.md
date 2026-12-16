# ADR-0024: The model-driven assistant runs only Countersign's tools through the approval gate

- **Status:** Accepted
- **Date:** 2026-12-16
- **Traces to:** JD-P2, JD-S1, JD-S2

## Context

Countersign has an MCP server that gives a language model its agent's
tools, and the server's own tests show what those tools allow. Until now,
something else hosted the model: the two live runs used Claude Code,
started by hand. Nothing in this repository ran a model in a loop of its
own, and `docs/traceability.md` said so.

The skill asked for is building with an agent framework, not only exposing
tools to one. The Claude Agent SDK is Claude Code as a library. By default
its model has the full set of built-in tools: it can read and write files
and run shell commands. None of that may reach a process that holds a
Countersign key, a database path, or an API credential.

## Decision

The `assistant` command starts one session of the Claude Agent SDK whose
only tools are this installation's own MCP server, on the same database
and under the assistant's key:

- **No built-in tool.** The session's `tools` list is empty.
- **No machine configuration.** `strict_mcp_config`, empty
  `setting_sources`, `skills` and `plugins` stop the SDK loading anything
  from the machine it runs on.
- **One MCP server.** The command that the SDK starts is `python -m
  countersign mcp`, the same server `docs/mcp.md` describes, with the
  same gate: no tool to approve, an agent-role key, and the audit log
  recording every action under the assistant's name.
- **Tools denied without a prompt.** `permission_mode` is `dontAsk` and
  only `mcp__countersign__*` is allowed, so anything else the SDK might
  offer is refused silently rather than prompting.
- **The extraction stays rules-only.** The child process's
  `ANTHROPIC_API_KEY` is set to an empty string, so `assess_request`
  builds the rules extractor, not the Claude one. Otherwise every
  assessment the model asks for would be a second, unannounced model call
  on the extractor's own default model.
- **Bounded.** The run stops at a turn limit (default 40) and a cost
  limit (default 0.50 USD).

The SDK is an optional dependency in `requirements-assistant.txt`, not in
`requirements.txt` or the lock file. The runtime, the container and the
demo do not need it.

## Consequences

- The gate is unchanged. The model reaches Countersign only through the
  MCP server, so ADR-0001 and ADR-0013 hold by the same mechanism.
- ADR-0006 holds. Without the SDK or a key the command exits cleanly,
  and nothing else imports the SDK.
- The model is as good at the work as the model is. The suite shows
  what tools the model is given and how a run is reported, not how well
  it works.

## Alternatives considered

| Option | Why not |
|---|---|
| A hand-written tool loop on the Messages API | An agent, not an agent framework; and a second place to keep the tool definitions |
| In-process SDK tools wrapping `operations` | A second tool surface beside the MCP server |
| LangGraph or another framework | A new dependency family and its own tool format |
| Leave built-in tools on and deny them by permission | Tools the model can see are tools it will try |
| Make the SDK a runtime dependency | It bundles a large program the demo and the container never use |

## Known gaps

- The suite runs no model. It checks the options, drives the loop with
  a scripted stand-in, and a free dry check confirms the real SDK gives
  the model only Countersign's tools. How well the model works the inbox
  needs a live run, which costs money.
- The SDK's surface may move. The option names are checked against the
  installed SDK in the suite; the dry check covers what a name check
  cannot.
- The extraction the model's tools use is rules-only. It could extract
  less than the Claude extractor would.

## Enforced by

- `tests/test_assistant.py`: options validation, tool isolation, stray
  tool detection, server configuration, bounds, the full run loop, CLI
  commands and missing-prerequisite cases
- `scripts/assistant_dry_check.py`: runs the real SDK with an invalid key
  and asserts no built-in tool is offered
