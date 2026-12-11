# M0: Foundation - Design

- **Status:** Shipped (frozen)
- **Implements:** M0-REQ-01 to M0-REQ-06

## Approach

**Layout.** `src/countersign/` (src layout, so tests run against the package
path rather than whatever happens to be in the working directory), `tests/`,
`docs/`, `specs/`, `scripts/`. Tool configuration in one `pyproject.toml`.
The project is run from source rather than packaged; pytest adds `src` to the
path.

**Dependencies.** `requirements.txt` holds runtime dependencies and grows
milestone by milestone, so each dependency arrives in the commit that first
needs it. `requirements-dev.txt` includes it and adds pytest and a pinned ruff.

**Configuration.** `countersign/config.py` with a frozen `Settings`
dataclass read from the environment, and a module-level
`CREDENTIAL_ENV_VARS` tuple. Every live integration added later registers its
variables there in the same commit.

**Tests.** `tests/conftest.py` with an autouse fixture that `monkeypatch`es
away every variable in `CREDENTIAL_ENV_VARS`, and a guard test that scans
`config.py` for credential-like variable names missing from the tuple.

**CI.** `.github/workflows/ci.yml`: a `lint` job (`ruff check` and
`ruff format --check`) and a `test` job over a Python version matrix.
Read-only token permissions, pip caching, no secrets, superseded runs
cancelled.

## Decisions

- **Formatter enforced from the first commit.** The previous prototype could
  not adopt `ruff format` later because it would have rewritten about 1,070
  lines and buried their history. On an empty repository it costs nothing, so
  it is on from the start.
- **Explicit lint rule set** rather than ruff's defaults, so a ruff upgrade
  cannot silently change what CI enforces.
- **Invariants become ADRs before code.** Each ADR states the milestone that
  will enforce it and the test that will prove it. When that milestone lands,
  the ADR's `Enforced by` section is filled in (a typo-level edit, allowed by
  the ADR rules, because it records evidence rather than changing the
  decision).
- **Fix known gaps by design.** Reading the previous prototype found four
  places where an invariant was only partly enforced. The ADRs here state
  the stronger rule from the start (see ADR-0001, 0003, 0004, 0008).

## Alternatives considered

| Option | Why not |
|---|---|
| flake8 + isort + black | Three tools for what ruff does in one |
| Poetry / uv project files | Adds a tool to learn and explain; pip and requirements files are what the posting's team most likely uses, and are enough here |
| CI added later, as before | Everything built before it is unchecked; the point of the rebuild is to check from the start |

## Risks and open questions

- Python 3.13 is not installed locally, so the 3.13 CI leg is first verified
  on GitHub.
- GitHub Actions versions (`actions/checkout`, `actions/setup-python`) are
  pinned to major versions; confirm they are current when the first run goes
  green.

## Verification

| Requirement | How it is shown |
|---|---|
| M0-REQ-01 | `pytest` and `ruff` pass locally in a fresh virtual environment |
| M0-REQ-02 | `test_settings_need_no_credentials` |
| M0-REQ-03 | `test_exported_credentials_are_ignored`, the guard test; and a manual run with fake credentials exported |
| M0-REQ-04 | The CI run on the M0 pull request, with lint and both test legs green |
| M0-REQ-05 | `docs/adr/` contents |
| M0-REQ-06 | README, `CLAUDE.md`, `.github/pull_request_template.md` |
