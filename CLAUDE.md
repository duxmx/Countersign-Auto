# CLAUDE.md

Project context for a coding agent. Read this before making changes.

## 1. What this is

**Countersign: governed automation for vendor risk onboarding.** An agentic
assistant that automates the paperwork of vendor onboarding and cyber risk
assessment (reading requests, assessing risk, drafting questionnaires and
tickets, tracking status) while a human countersigns every action before it
reaches another system.

It is a portfolio project built against one job posting. The relevant lines
of that posting have permanent IDs in `docs/traceability.md`. **Every
engineering decision should trace to one of them.** When two approaches are
otherwise equal, prefer the one that demonstrates a posting line.

Author: Maddux Taukave-Castro.

### Push back

Plans and ADRs here are reasoned defaults, not law. If a requirement looks
misordered, an invariant over- or under-specified, or existing code wrong, say
so and propose the alternative. Flagging a flawed assumption is worth more
than implementing it faithfully.

### The honesty rule

This repo backs a job application. Everything claimed in the README, the docs
or an interview must be true of the code.

- No README or doc claim the code does not implement.
- No requirement or traceability row marked done until its tests pass.
- Anything mocked, stubbed or untested against a live system says so, in the
  README and in the relevant docstring.

## 2. Where things are

| What | Where |
|---|---|
| Posting lines, evidence matrix | `docs/traceability.md` |
| Design decisions and invariants | `docs/adr/` |
| Milestone plans and results | `specs/m<n>-*/` |
| How a milestone is worked | `specs/README.md` |
| Code | `src/countersign/` |
| Tests | `tests/` |
| Manual checks against live systems | `scripts/` |
| Held-out evaluation set, labelling guide | `evaluation/` |

## 3. Invariants

Recorded as ADR-0001 to ADR-0008. If a change would break one, stop and flag
it. Changing one means a superseding ADR, never an edit.

1. No principal can approve its own proposal, whatever its role (ADR-0001).
2. Ingestion is idempotent on the source message ID (ADR-0002).
3. Every write to a mutable row is version-checked (ADR-0003).
4. The audit log is append-only, enforced by the database (ADR-0004).
5. Risk tiering is deterministic policy, not model output (ADR-0005).
6. The system runs and is tested with zero credentials (ADR-0006).
7. Unknown is risky, not safe (ADR-0007).
8. The extractor never invents a vendor name, checked in code (ADR-0008).

## 4. Milestones

Each is planned in `specs/` before it is built. Order is a plan, not a law.

| Milestone | Scope | Posting lines |
|---|---|---|
| M0 Foundation | skeleton, config, CI, ADRs, docs | JD-R5, JD-Q4, JD-Q5 |
| M1 Data layer | schema, indexes, idempotency, locking, audit log | JD-R4, JD-Q3 |
| M2 Auth | API keys, roles, permissions | JD-R5, JD-P4 |
| M3 Extraction | heuristic and LLM extractors behind one schema | JD-P1, JD-R1 |
| M4 Risk policy | tiering and questionnaires | JD-P4, JD-S2 |
| M5 Connectors | email and ticketing, with mocks; retries, logging | JD-R2, JD-Q2, JD-R5 |
| M6 Agent | orchestration with the approval gate | JD-S2, JD-S3 |
| M7 MCP server | the agent's tool surface | JD-S1, JD-P2 |
| M8 Dashboard | approval queue, requests, audit trail | JD-R3, JD-P3 |
| M9 REST API | serve the workflow over HTTP | JD-Q2, JD-P3 |
| M10 Key management | add principals, issue and revoke keys, no lockout | JD-R5, JD-P4 |
| M11 Close by hand | a reviewer closes a stuck request, with a reason | JD-S3, JD-R3 |
| M12 Evaluation set | held-out labelled requests; measure extraction | JD-R1, JD-P1 |
| M13 Single sign-on | people sign in with Microsoft; keys for software | JD-R5, JD-P4 |

Later: key expiry (M14), closing the questionnaire loop, a second ITSM
backend, webhooks, PostgreSQL, an agent framework. Out of scope:
multi-tenancy, secrets managers, rate limiting, deployment beyond local.

## 5. Git workflow

The commit history is part of the deliverable. A reviewer will read it.

**Plan first, then work, pushing both** (ADR-0009):

1. Branch `feat/m<n>-<slug>`. Commit the plan (`docs(specs): plan M<n> ...`)
   and **push before writing code**.
2. One task at a time. Commit at every working checkpoint where tests pass,
   and **push after every commit**. Never batch a milestone into one commit.
3. Write `results.md`, commit and push, then open the pull request.

Branch prefixes: `feat/`, `fix/`, `docs/`, `test/`, `refactor/`, `chore/`.

**Commit messages:** Conventional Commits, imperative, subject under 72
characters, no trailing period. Body explains why, not what. Spec work ends
with a `Refs:` footer (`Refs: M1-REQ-03, M1-T04`). Types: `feat`, `fix`,
`docs`, `test`, `refactor`, `perf`, `build`, `ci`, `chore`, `style`.

**No attribution.** No `Co-Authored-By:` trailers, no "Generated with"
footers, no tool names in commit messages, PR titles or PR descriptions. Check
before pushing: `git log -1 --format=%B`.

Never force-push `main`. Never commit `.env`, databases, keys or tokens; if a
secret is committed, rotate it, because removing it from history is not
enough. `.claude/` holds local tooling and stays untracked.

## 6. Conventions

**Code:** Python 3.11+. `from __future__ import annotations` in modules. Type
hints on public functions. pydantic for anything crossing a trust boundary
(model output, HTTP bodies). Docstrings explain why, not what. No bare or
blind `except`; a deliberate catch-all at a system boundary carries a
`# noqa: BLE001 <reason>`. External calls go through the retry helper (from
M5). New permissions go in the permission table, never ad hoc checks.

**Tests:** every bug fix ships with a regression test in the same commit.
Tests name the behaviour (`test_vague_email_refuses_to_guess_a_vendor`), and
spec tests carry a `Covers:` docstring line. No network in tests. The suite
only grows.

**Docs:** update `docs/traceability.md` when a status changes, and the
relevant ADR's `Enforced by` when its milestone lands. No em dashes in prose.

## 7. Commands

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Windows
pytest
ruff check .
ruff format .
```

## 8. Definition of done

1. `pytest`, `ruff check .` and `ruff format --check .` pass.
2. New behaviour has tests, including failure cases, with `Covers:` lines.
3. Still runs with zero credentials.
4. No invariant broken, or a superseding ADR explains the change.
5. Docs, ADR evidence and `docs/traceability.md` updated.
6. Task ticked in `tasks.md`; commit has a `Refs:` footer and no attribution.
7. Pushed.

If something was worked around rather than solved, or you are unsure a change
is correct, say so plainly. A known gap that is written down is fine. A silent
one is not.
