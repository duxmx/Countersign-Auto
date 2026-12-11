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

- M4: `assess()` in `src/countersign/risk/policy.py` is a pure function of
  the facts, with fixed weights, tier thresholds and floor rules; every
  assessment records `POLICY_VERSION`. Tests: `test_tier_boundaries` (each
  edge), `test_rationale_names_every_contributing_signal` (points add up to
  the score), `test_same_facts_same_assessment`, the floor tests, and
  `test_sample_emails_get_their_expected_tiers` against hand-computed tiers.
  `test_policy_document_matches_the_code` keeps `docs/risk-policy.md` in step.

## Known gaps

- The weights are judgement, not calibrated against real incidents; the
  policy document says so.
- A tier is only as good as the facts. A wrong but confident category from
  extraction gives a wrong tier; only unknowns are handled.
