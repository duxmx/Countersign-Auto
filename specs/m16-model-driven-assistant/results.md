# M16: A model-driven assistant on an agent framework - Results

- **Status:** Shipped
- **Branch:** `feat/m16-model-driven-assistant`

## What was delivered

One module (`src/countersign/assistant.py`) with two functions:
`build_options` returns the keyword arguments for the Claude Agent SDK's
`ClaudeAgentOptions`, turning off every built-in tool and loading nothing
from the machine; `run` iterates the SDK's messages, checks the tools
offered, logs each tool call by name, and returns an `Outcome` dataclass.

The `assistant` command (`python -m countersign assistant`) starts a
session whose only tools are this installation's own MCP server, under the
assistant's key. The default task works the inbox: check mail, assess and
plan each new request, carry out approved actions, track tickets, report.

The SDK is an optional dependency in `requirements-assistant.txt`. The
runtime, the container and the demo do not need it.

26 tests cover the options, the run loop, the command, error cases, import
isolation, and the full option set against the real SDK's fields. A free
dry check (`scripts/assistant_dry_check.py`) confirms the real SDK
(v0.2.195) gives the model only Countersign's tools and no built-in ones.

ADR-0024 records the decision. `docs/mcp.md`, `docs/architecture.md`,
`docs/deployment.md`, the README, `SECURITY.md` and
`docs/traceability.md` are updated.

## Where the plan changed, and why

The plan held. The design called for one module, one command, the SDK as
an optional dependency, a free dry check, and docs. Each was delivered as
planned.

## What is still only partly done

- The assistant has not been run against the live API. The tests use a
  scripted stand-in; the dry check costs nothing. How well the model works
  the inbox needs a live run.
- The extraction inside the tools is rules-only. It could extract less
  than the Claude extractor would.

## Verification

| Requirement | Evidence |
|---|---|
| M16-REQ-01 | `test_the_command_runs_a_session`, `test_the_command_prints_the_report`, the three missing-prerequisite tests |
| M16-REQ-02 | `test_no_built_in_tool`, `test_strict_mcp_config`, `test_no_setting_sources_skills_or_plugins`, `test_a_stray_tool_is_logged_and_makes_ok_false`, `test_the_system_prompt_is_not_the_default`; the dry check's `no_builtin` and `only_ours` assertions |
| M16-REQ-03 | `test_the_model_is_configurable`, `test_turns_and_cost_are_bounded`, `test_a_run_that_hit_its_bound_reports_the_ending` |
| M16-REQ-04 | `test_the_mcp_servers_env_empties_the_anthropic_key` |
| M16-REQ-05 | `test_each_tool_call_is_logged_by_name`, `test_the_key_is_not_in_the_options_repr` |
| M16-REQ-06 | the MCP server's existing tests; `test_the_session_names_no_other_server` |
| M16-REQ-07 | the full suite, the dry check script, `test_every_option_is_a_real_sdk_field` |
| M16-REQ-08 | ADR-0024, docs/mcp.md, docs/architecture.md, docs/deployment.md, README, SECURITY, traceability |
