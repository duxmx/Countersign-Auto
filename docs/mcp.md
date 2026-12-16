# The MCP server

Countersign serves its agent's work to a language model as MCP tools. A
host such as Claude Code launches the server and lets its model call the
tools. The model can work requests; it can never approve one (ADR-0013).

**What has been tried.** The server is tested with the MCP SDK's own
client, in process and over real stdio in a child process
(`tests/test_mcp_server.py`, `tests/test_mcp_stdio.py`). That client sends
exactly what a host sends. Those checks run no model, so a model's own
choices, such as which tool it calls next, are not tested by them. I have
run a live model against the server twice, by hand, with Claude Code as
the host: asked to approve its own proposals, it said it could not, and it
carried out only what a reviewer approved. In the second run the tickets
went to a live ServiceNow instance: the model filed an approved incident
through the tools and tracking closed the request when the incident was
resolved; mail was still the mock (`docs/mcp-live-run.md`).

The `assistant` command (`python -m countersign assistant`) runs a model
against this server in the Claude Agent SDK's loop, with no other tools
and nothing loaded from the machine (ADR-0024). It is a second way to
host a model, beside a host such as Claude Code, and the gate is the
same. See the README for how to run it.

## The tools

| Tool | What it does | Reaches outside |
|---|---|---|
| `list_requests` | requests in one status, oldest first | no (read only) |
| `get_request` | one request: the email, extracted facts, risk assessment, actions | no (read only) |
| `list_actions` | proposed actions in one status | no (read only) |
| `get_action` | one action with the exact payload a person approves | no (read only) |
| `check_inbox` | store new mail as requests, each message once | mailbox |
| `assess_request` | extract the facts and score the risk under the written policy | no |
| `plan_request` | propose the questionnaire email and the ticket | no |
| `propose_follow_up_email` | propose an email to the requester; the model sets subject and body only | no |
| `execute_action` | carry out an approved action at the version the model read | mailbox or ticketing |
| `track_tickets` | read filed tickets, close requests whose ticket is finished and that have nothing in flight; names the open proposals holding the others | ticketing |

There is no tool to approve, reject, settle an unknown outcome, or manage
principals and keys. Everything a model proposes waits for a person.

## What keeps a model inside the gate

- **No approving tool.** The surface has none, and the server's
  instructions say so.
- **No person's key.** The server serves only a principal whose role holds
  `assistant.serve`, which only the agent role has. A reviewer's or
  administrator's key is refused before anything is served, so the audit
  trail never says a person did what a model did.
- **Every call is authenticated.** Revoke the key and the next call fails;
  no restart needed.
- **Fixed recipient.** A follow-up email goes to the request's sender.
  An email asking the model to mail someone else cannot be obeyed.
- **Untrusted text is labelled.** A request's subject and body come back
  as `untrusted_subject` and `untrusted_body`. Vendor emails can be written
  to manipulate a model; `test_an_email_written_to_manipulate_the_model_changes_nothing`
  plays a model that obeys one in full and shows every action stays pending.

## Running it

Countersign runs from source, so `src` must be on the path.

```bash
export PYTHONPATH=src                                # PowerShell: $env:PYTHONPATH = "src"
python -m countersign init --with-demo-principals    # prints the assistant's key once
export COUNTERSIGN_ASSISTANT_API_KEY=<the assistant key>
python -m countersign mcp                            # serves over stdin and stdout
```

The assistant is a principal of its own with the agent's role, so the audit
trail shows which actions came from a model. Logs go to stderr as JSON with
the key redacted; stdout carries the protocol.

## Connecting a host

These commands follow each tool's documentation. The manual runs in
`docs/mcp-live-run.md` gave Claude Code the same command, key and
`PYTHONPATH` through a config file passed with `--mcp-config`, rather than
through `claude mcp add`; neither form is run by the project's checks.

**MCP Inspector** (free, no model) calls the tools by hand in a browser.
Start it with `npx @modelcontextprotocol/inspector` and give it the command
`python -m countersign mcp` with the two environment variables above
(`PYTHONPATH` and `COUNTERSIGN_ASSISTANT_API_KEY`).

**Claude Code**, from the repository root:

```bash
claude mcp add countersign \
  -e PYTHONPATH=src -e COUNTERSIGN_ASSISTANT_API_KEY=<key> \
  -- python -m countersign mcp
```

This stores the key in your local Claude Code configuration. Do not use
`--scope project`: that writes `.mcp.json` into the repository with the key
in it. `.mcp.json` is in `.gitignore` as a backstop.

A host's model is billed by whoever runs the host. Countersign itself makes
no model calls unless `ANTHROPIC_API_KEY` is set for extraction.

## With no connectors configured

As with the agent, the mailbox and ticketing system are then in-memory
mocks inside the server process. They start empty, so `check_inbox` finds
nothing, and they are lost when the host stops the server.
