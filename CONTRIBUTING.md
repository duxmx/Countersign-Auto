# How this repo is worked

The rules I follow for every change here. The history is part of the
project: anyone reading it should be able to see what was planned, what
was built, and why the two differ.

## Claims match the code

- Nothing in the README or the docs claims what the code does not do.
- No requirement or traceability row is marked done until its tests pass.
- Anything mocked, stubbed or never run against a live system says so, in
  the README and in the relevant docstring.

## Invariants

Each is recorded as a decision record (ADR-0001 to ADR-0008) and enforced
in code or by the database. Changing one takes a new ADR that supersedes
it, never an edit.

1. No principal can approve its own proposal, whatever its role (ADR-0001).
2. Ingestion is idempotent on the source message ID (ADR-0002).
3. Every write to a mutable row is version-checked (ADR-0003).
4. The audit log is append-only, enforced by the database (ADR-0004).
5. Risk tiering is deterministic policy, not model output (ADR-0005).
6. The system runs and is tested with zero credentials (ADR-0006).
7. Unknown is risky, not safe (ADR-0007).
8. The extractor never invents a vendor name, checked in code (ADR-0008).

## Plan first, then build

Every milestone is planned in `specs/` before any code (ADR-0009,
`specs/README.md`):

1. A branch, `feat/m<n>-<slug>`. The plan is committed as
   `docs(specs): plan M<n> ...` and pushed before any code.
2. One task at a time, committed whenever the tests pass, and pushed after
   every commit. A milestone is never one commit.
3. `results.md` last: what matched the plan, what did not, and why. Then
   the pull request, merged with a merge commit once CI passes.

Other branches use `fix/`, `docs/`, `test/`, `refactor/` or `chore/`.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/), in the
imperative, with a subject under 72 characters and no trailing period. The
body says why, not what. Spec work ends with a `Refs:` footer naming the
requirements and tasks it serves, for example `Refs: M1-REQ-03, M1-T04`.

Never force-push `main`. Never commit `.env` files, databases, keys or
tokens. A secret that reaches a commit is rotated, because removing it from
the history is not enough.

## Code

- Python 3.11 or later, with `from __future__ import annotations`.
- Type hints on public functions.
- pydantic for anything that crosses a trust boundary: model output and
  HTTP bodies.
- Docstrings explain why, not what.
- No bare or blind `except`. A deliberate catch-all at a system boundary
  carries `# noqa: BLE001` with its reason.
- External calls go through the retry helper (`connectors/http.py`,
  ADR-0011).
- New permissions go in the permission table, never in ad hoc checks.

## Tests

- Every bug fix comes with a regression test in the same commit.
- Tests are named for the behaviour they show, for example
  `test_vague_email_refuses_to_guess_a_vendor`.
- Spec tests carry a `Covers:` line in their docstring.
- No network in tests. The suite only grows.

## Docs

`docs/traceability.md` changes when a status does, and an ADR's
`Enforced by` when its milestone lands.

## Commands

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Windows
pytest
ruff check .
ruff format .
```

## Dependencies

`requirements.txt` gives ranges; `requirements.lock` pins every package,
with hashes, for every platform. After changing `requirements.txt`,
regenerate it with [uv](https://docs.astral.sh/uv/):

```bash
uv pip compile requirements.txt --universal --generate-hashes --python-version 3.11 --no-header -o requirements.lock
```

## Definition of done

1. `pytest`, `ruff check .` and `ruff format --check .` pass.
2. New behaviour has tests, including failure cases, with `Covers:` lines.
3. It still runs with zero credentials.
4. No invariant is broken, or a superseding ADR explains the change.
5. Docs, ADR evidence and `docs/traceability.md` are updated.
6. The task is ticked in `tasks.md`, and the commit has a `Refs:` footer.
7. It is pushed.

Anything worked around rather than solved is written down where the next
reader will find it.
