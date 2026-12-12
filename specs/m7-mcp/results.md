# M7: MCP server - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M7-REQ-01 A tool surface over the operations | yes | `src/countersign/mcp/`; `test_exactly_the_planned_tools_are_served`, `test_read_tools_are_listed_with_schemas_and_marked_read_only`, `test_tools_that_reach_outside_say_so`, `test_a_model_works_a_request_from_inbox_to_proposals`; `view_request` and `view_action` in `tests/test_operations_view.py` and the operation matrix |
| M7-REQ-02 No tool can countersign | yes | ADR-0013; `test_only_the_agent_role_may_serve_a_model`, `test_a_persons_key_is_refused_at_start`, `test_a_key_revoked_mid_session_stops_working_at_once`, `test_a_pending_action_cannot_be_executed` |
| M7-REQ-03 What a model writes still goes through the gate | yes | `test_a_follow_up_goes_only_to_the_requester`, `test_an_approved_action_is_executed_at_the_version_read` |
| M7-REQ-04 Untrusted text is labelled | yes, for the email itself | `test_a_request_is_read_with_its_text_marked_untrusted`, `test_the_instructions_say_no_tool_can_approve`, `test_an_email_written_to_manipulate_the_model_changes_nothing` |
| M7-REQ-05 Failures a model can act on | yes | `test_a_missing_id_is_a_refusal_that_says_so`, `test_an_argument_outside_its_schema_is_refused`, `test_a_crash_reaches_the_model_without_its_detail` |
| M7-REQ-06 Running it | yes, with the SDK's client; no host tried | `python -m countersign mcp`; `test_the_server_speaks_mcp_over_stdio` (a child process over real stdio), `test_mcp_refuses_a_reviewers_key_before_serving`; `docs/mcp.md` |

Suite: 640 passed (600 before M7), none skipped, run with warnings treated
as errors, with plain `pytest` as CI runs it. `ruff check` and
`ruff format --check` pass.

Deliberately breaking the code confirmed that the key tests can fail.
Authenticating once at start instead of on every call failed the
revocation test; letting the follow-up tool take a recipient failed the
recipient test; importing the Claude SDK at module level failed the
startup test.

## Where the plan changed, and why

- **The Claude SDK is now imported only when a key is set.** Not in the
  plan. Timing the new subprocess tests showed every command spent about
  five seconds starting, three and a half of them importing an SDK that a
  keyless run never uses. An MCP host launching the server would have felt
  it. Startup is now under a second, and a test checks in a fresh
  interpreter that the SDK stays unimported.
- **The MCP SDK is imported only by the `mcp` command,** for the same
  reason: about two seconds that `init` and `agent` do not need.
- **The auditor's key is refused too.** The plan named reviewer and
  administrator keys; the permission table refuses every role but the
  agent's, and the test covers all three.
- **No verbatim MCP Inspector command.** Its flags were not checked, so
  `docs/mcp.md` says what to give it rather than printing a command that
  might be wrong. The Claude Code command was checked against
  `claude mcp add --help`.
- **`.mcp.json` is ignored.** A host's project-scoped configuration would
  hold the assistant's key in the repository.

## What was learned

- The MCP SDK ignores arguments a tool's schema does not name, rather than
  refusing them. A model that passes a `to` address to the follow-up tool
  is not told it was dropped. The first version of the test accepted
  either behaviour; it now pins the actual one.
- In mcp 2.x, `FastMCP` is `MCPServer`, and sync tools run on a worker
  thread. Reading the installed source before writing the plan caught
  both; the second decided the connection-per-call design.

## Known gaps carried forward

- **No live model or host has been run against the server.** The tests
  show what the tools allow, not what a model chooses to do. Connecting
  Claude Code or the MCP Inspector, as `docs/mcp.md` describes, is the
  next manual check.
- Unknown tool arguments are ignored without telling the model; the action
  it gets back shows what was really proposed.
- Vendor facts and drafted payloads come from untrusted text without being
  in fields named untrusted; the server's instructions cover them.
- With no connectors configured, the mocks inside the server start empty
  and do not outlive it, as with the agent (M6).
- Unchanged: the live connectors have not met a live system, and the
  Claude extractor is tested with a stubbed client only.
