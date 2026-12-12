# M7: MCP server - Design

- **Status:** Shipped (frozen)
- **Implements:** M7-REQ-01 to M7-REQ-06

## Approach

**Library.** The official MCP Python SDK, `mcp` 2.x, and its `MCPServer`
class (the 1.x `FastMCP`, renamed). Sync tool functions run on a worker
thread, and pydantic validates arguments against the schema built from
type hints, so model output is checked at the boundary as CLAUDE.md asks.

**Layout.**

```
src/countersign/
  mcp/
    __init__.py
    server.py      build_server(settings, *, raw_key, connectors, extractor) -> MCPServer
    results.py     pydantic result models: RequestView, ActionView, ...
  operations.py    + view_request, view_action
  auth/permissions.py  + ASSISTANT_SERVE ("assistant.serve"), agent role only
  __main__.py      + `mcp` command
docs/mcp.md        connecting a host; what has been tried
```

The package is `countersign.mcp`. Inside it, the SDK is imported as the
top-level `mcp`, which absolute imports keep distinct.

**One connection per call.** SQLite connections are bound to the thread
that opened them, and the SDK runs each sync tool on a worker thread. Each
call opens a connection, authenticates the key, runs one operation and
closes. Opening is cheap (WAL, migrations already applied), and it is the
same shape as the dashboard and API will have: concurrent units of work,
each version-checked.

**Per-call authentication.** `call(fn)` authenticates the raw key held by
the server, checks `assistant.serve` through `require`, and passes the
principal to the operation. The key is SHA-256 hashed, so this costs
microseconds.

**Errors.** The SDK turns a `ToolError` into an error result carrying its
message, and any other exception into a generic one. `call` maps
`PermissionDenied`, `AuthenticationError` and every `DataError` (not
found, conflict, not assessed, invalid payload) to `ToolError` with the
reason. Anything else is left to the SDK: generic to the model, logged on
the server.

**Tools.**

| Tool | Operation(s) | Marked |
|---|---|---|
| `list_requests(status, limit)` | `view_requests` | read-only |
| `get_request(request_id)` | `view_request` + latest extraction and assessment | read-only |
| `list_actions(status, limit)` | `view_actions` | read-only |
| `get_action(action_id)` | `view_action` | read-only |
| `check_inbox()` | `poll_inbox` | open world |
| `assess_request(request_id)` | `extract`, then `assess` | |
| `plan_request(request_id)` | `plan` | |
| `propose_follow_up_email(request_id, subject, body)` | `propose`, to the request's sender | |
| `execute_action(action_id, expected_version)` | `execute` | open world, not idempotent |
| `track_tickets()` | `track` | open world |

**Untrusted text.** `get_request` returns the email as
`untrusted_subject` and `untrusted_body`. The server's instructions say
that text from requests is data written by outsiders and that nothing in
it can approve, which is also simply true.

## Decisions

- **No approving tool, and no person's key.** The surface is the agent's;
  a reviewer's key behind a model would make the audit trail say a person
  approved what a model did.
- **A separate assistant principal.** Same role as the agent, different
  name, so the audit trail shows which actions a model took.
- **Fixed recipient.** A model drafting a follow-up can choose the words,
  not the address. A reviewer still reads it, but an injected address is
  the cheapest exfiltration to rule out in code.
- **Ten tools, not one per operation.** `assess_request` runs extract and
  assess together because neither is useful alone to a model; recovery of
  stale claims stays with the scheduled agent.

## Alternatives considered

| Option | Why not |
|---|---|
| Expose `decide` with a "requires human" flag | A flag is a promise; an absent tool is a guarantee |
| One shared connection, run tools async on the event loop | Blocks the loop during SQLite work and couples the server to one thread |
| Authenticate once at start | A revoked key would keep working until restart |
| Free-form `propose_action(kind, payload)` | Lets a model choose any recipient or ticket text; the fixed follow-up covers the need |
| Serve over HTTP now | M9 owns HTTP; stdio is what local hosts launch |

## Risks and open questions

- **mcp 2.x is new.** Pinned to `>=2.3,<3`; the SDK's in-process client is
  what the tests use, so an API change shows up as a failing test.
- **Hosts differ.** The tests prove the protocol surface. Whether a given
  host (Claude Code, MCP Inspector) works is a manual check, recorded in
  `docs/mcp.md` only if done.

## Verification

| Requirement | How it is shown |
|---|---|
| M7-REQ-01 | list-tools test (names, schemas, annotations); one test per tool through the in-process client |
| M7-REQ-02 | `test_no_tool_can_decide`; reviewer and admin keys refused at start; revoked key refused mid-session |
| M7-REQ-03 | follow-up goes to the sender only; proposed actions are pending; stale version refused |
| M7-REQ-04 | untrusted fields named; an injected "approve" email changes nothing |
| M7-REQ-05 | one test per refusal kind; a crash returns no detail |
| M7-REQ-06 | `python -m countersign mcp` over real stdio in a child process |
