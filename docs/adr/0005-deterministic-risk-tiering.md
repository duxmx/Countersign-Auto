# ADR-0005: Risk tiering is deterministic policy, not model output

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-P4, JD-R1, JD-P1

## Context

A reviewer asking "why is this vendor Critical?" needs a rule, not "the model
said so". Model output also varies between runs, which makes tiers
irreproducible and untestable.

## Decision

The language model extracts facts only. A weighted rule set in code assigns
the tier and produces a rationale that names every signal that contributed.

## Consequences

Tiering is only as good as the extracted facts, and the policy is maintained
by hand. In return, tiers are testable, explainable and stable.

## Enforced by

- Planned in M4: tier boundary tests, and a test that the rationale names
  every contributing signal.

## Known gaps

None yet.
