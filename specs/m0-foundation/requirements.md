# M0: Foundation - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R1, JD-R5, JD-R6, JD-Q4, JD-Q5
- **Related ADRs:** ADR-0001 to ADR-0009 (written in this milestone)

## Problem

Nothing exists yet. Every later milestone needs somewhere to put code, a way
to prove it works on every push, and written decisions to build against. The
previous prototype of this project added CI and decision records after the
code; this rebuild puts them first, so nothing is built without being checked
and nothing is decided without being written down.

## Requirements

### M0-REQ-01: Runnable skeleton

WHEN a developer clones the repo and installs `requirements-dev.txt`
THE SYSTEM SHALL import the `countersign` package and run `pytest` and
`ruff` successfully.

- **M0-REQ-01a** `src/countersign` package with a version string.
- **M0-REQ-01b** Runtime and development dependencies are separate files; the
  linter version is pinned.
- **M0-REQ-01c** At least one test runs and passes.

### M0-REQ-02: Configuration with safe defaults

WHEN the system starts with no environment variables set THE SYSTEM SHALL
start with defaults that need no credentials.

- **M0-REQ-02a** All settings come from one `Settings` object.
- **M0-REQ-02b** One list names every environment variable that can enable a
  live service or carries a secret.

### M0-REQ-03: Credential-free tests by construction

WHEN tests run on any machine THE SYSTEM SHALL ignore credentials exported in
the shell.

- **M0-REQ-03a** An autouse fixture clears every variable in the M0-REQ-02b list.
- **M0-REQ-03b** A guard test fails if configuration reads a credential-like
  variable that is missing from that list.

### M0-REQ-04: Continuous integration

WHEN a commit is pushed to any branch, or a pull request targets `main`,
THE SYSTEM SHALL lint, format-check and test the code and report the result.

- **M0-REQ-04a** Lint, format and test failures each fail the run.
- **M0-REQ-04b** Tests run on Python 3.11 and the newest version the
  dependencies support.
- **M0-REQ-04c** The workflow defines no secrets.

### M0-REQ-05: Decisions written before code

- **M0-REQ-05a** An ADR process (append-only, superseding never rewriting).
- **M0-REQ-05b** The eight design invariants are recorded as ADR-0001 to
  ADR-0008 before the code that implements them, each naming the milestone
  that will enforce it and how it will be tested.
- **M0-REQ-05c** The working method is recorded as an ADR.

### M0-REQ-06: Project documentation and contribution flow

- **M0-REQ-06a** README stating what the project is, its status, and how to
  run the checks.
- **M0-REQ-06b** `CLAUDE.md` giving a coding agent the project context,
  conventions and invariants.
- **M0-REQ-06c** A pull request template that asks for IDs covered,
  invariants touched, verification and known gaps.

## Out of scope

- Any product behaviour. M0 builds the workshop, not the product.
- Type checking and coverage thresholds.
- Branch protection on GitHub is a repository setting, not a file. It is a
  manual task, recorded in `results.md` when done.

## Invariants touched

None are implemented here. M0 writes them down (M0-REQ-05b), and M0-REQ-03
establishes the zero-credentials property (ADR-0006) for every later test.
