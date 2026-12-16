# ADR-0009: Plan-first, spec-driven development with traceability IDs

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-Q4, JD-Q5, JD-P5

## Context

The repository's history is part of what it demonstrates. A written,
reviewable statement of intent before implementation makes scope explicit,
lets the result be checked against the intent, and makes drift visible
instead of silently absorbed into the code. The SMAIRT research template
(PNNL) shows a useful rhythm: write the hypothesis, then the script, keep the
log, then write the analysis, with every step linked.

## Decision

Each milestone is planned in `specs/m<n>-*/` (requirements, design, tasks) and
the plan is committed and pushed before any implementation. Work proceeds one
task at a time, each commit pushed. A `results.md` closes the milestone by
comparing outcome to plan. Posting lines, requirements, tasks and decisions
carry permanent IDs that commits (`Refs:`), tests (`Covers:`) and pull
requests cite. Rules: `specs/README.md`.

## Consequences

Each milestone costs a short plan before code and a short analysis after. In
return, scope is agreed before implementation, drift is visible in history,
and any claim in `docs/traceability.md` can be checked against code and tests.

## Enforced by

- `.github/pull_request_template.md` (M0).
- `CONTRIBUTING.md` definition of done (M0).

## Known gaps

Enforcement is by review, not automation. A CI check that commits on feature
branches carry a `Refs:` footer could be added if this drifts.
