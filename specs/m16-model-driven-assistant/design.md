# M16: A model-driven assistant on an agent framework - Design

- **Status:** Shipped
- **Implements:** M16-REQ-01 to M16-REQ-08

## Approach

### One module

`src/countersign/assistant.py`:

```python
def build_options(settings, *, model, max_turns, max_cost) -> dict[str, Any]
async def run(task, options, *, query) -> Outcome
```

`build_options` returns plain keyword arguments for the SDK's
`ClaudeAgentOptions`, so the suite can check them without the SDK and
check them against the SDK when it is installed:

| Option | Value | Why |
|---|---|---|
| `tools` | `[]` | no built-in tool (M16-REQ-02a) |
| `mcp_servers` | `{"countersign": {command, args, env}}` | this installation's own server |
| `strict_mcp_config` | `True` | no MCP server from the machine's settings |
| `setting_sources` | `[]` | no settings from disk |
| `skills`, `plugins` | `[]` | nothing loaded from the machine |
| `allowed_tools` | `["mcp__countersign__*"]` | Countersign's tools need no prompt |
| `permission_mode` | `"dontAsk"` | anything else is denied, not asked |
| `system_prompt` | Countersign's own text | not the coding preset |
| `model`, `max_turns`, `max_budget_usd`, `effort` | the bounds | M16-REQ-03 |

The MCP server's command is `sys.executable -m countersign mcp`, so it
runs in the same environment as the command. Its `env` carries the
database path, the assistant's key, `PYTHONPATH`, and an empty
`ANTHROPIC_API_KEY`: the server reads an empty key as none and builds the
rules extractor (M16-REQ-04a).

`run` iterates the SDK's messages:

- the `init` system message: its tool list is checked against the prefix
  `mcp__countersign__`; strays are recorded (M16-REQ-02d);
- assistant messages: each tool-use block is logged by name with its
  `request_id` or `action_id` if it has one (M16-REQ-05a);
- the result message: turns, cost estimate, final text, error or not.

It never breaks out of the iteration, which the SDK warns against; a
stray tool is recorded and reported at the end, and stays denied by the
permission mode meanwhile.

### The command

`python -m countersign assistant [--task TEXT] [--model ID] [--max-turns N]
[--max-cost USD]`. The SDK is imported inside the command, as the MCP SDK
is, and an `ImportError` becomes the install hint. `ANTHROPIC_API_KEY` is
required explicitly: the SDK can also find a login on disk, and that must
not start a billed run by itself, the rule the extractor already follows
(M3-REQ-06b).

### The dependency

`claude-agent-sdk` goes in a new `requirements-assistant.txt` and in
`requirements-dev.txt`, not in `requirements.txt` or the lock file. The
runtime, the container and the demo do not need it.

### The free check

`scripts/assistant_dry_check.py` runs the real SDK with the real options
and an API key that is deliberately invalid. The session starts, reports
its tools, and fails at the first model call, which costs nothing. The
script asserts on the reported tools. I run it by hand; CI does not,
because it downloads and starts the SDK's bundled program.

## Decisions

- **The Claude Agent SDK**, because the tools are already an MCP server
  and the SDK hosts MCP servers natively. Nothing about the tools had to
  change.
- **The assistant talks to the MCP server as a separate process**, not
  to `operations` in process. One tool surface, tested once, and the
  model-driven path cannot drift from what `docs/mcp.md` describes.
- **Haiku by default.** The task is tool selection over a small, typed
  surface; the cheapest current model is the right first choice, and the
  flag is there if it proves too weak.

## Alternatives considered

| Option | Why not |
|---|---|
| A hand-written tool loop on the Messages API | It would be an agent, not an agent framework, which is the skill in question; and a second place to keep the tool definitions. |
| In-process SDK tools wrapping `operations` | A second tool surface beside the MCP server, to be kept equal by hand. |
| LangGraph or another framework | A new dependency family and its own tool format, for the same result. |
| Leave built-in tools on and deny them by permission | Tools the model can see are tools it will try. Not giving them is stronger than refusing them. |
| Make the SDK a runtime dependency | It bundles a large program the demo and the container never use. |

## Risks and open questions

- **The suite cannot show the model behaves.** It shows the command
  gives the model only the gated tools and reports what happened. How
  well a small model works the inbox needs a live run, which costs money
  and is the user's to start.
- **The SDK's surface moves.** The option names are checked against the
  installed SDK in the suite; the dry check covers what a name check
  cannot.
- **Prompt injection through an email.** Unchanged from the MCP server:
  the model reads untrusted text, and the tools bound what it can do with
  it. No new tool is added.

## Verification

| Requirement | How it is shown |
|---|---|
| M16-REQ-01 | Command tests with a scripted `query`; the three missing-prerequisite cases |
| M16-REQ-02 | Tests on the options; a scripted session that reports a stray tool; the dry check against the real SDK |
| M16-REQ-03 | Tests on the options and on a result that hit a bound |
| M16-REQ-04 | A test that starts the MCP server's settings from the child environment and gets the rules extractor |
| M16-REQ-05 | Log and output assertions, including that no key appears |
| M16-REQ-06 | The MCP server's existing tests; a test that the session names no other server |
| M16-REQ-07 | The suite itself, and `scripts/assistant_dry_check.py` |
| M16-REQ-08 | The docs and the traceability rows |
