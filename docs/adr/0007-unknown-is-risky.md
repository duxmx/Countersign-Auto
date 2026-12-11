# ADR-0007: Unknown is treated as risky, not safe

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-P4

## Context

An email that never states its data classification is not evidence that the
data is public. Scoring silence as safe would under-tier exactly the requests
written least carefully.

## Decision

Missing or unknown inputs raise the risk score: an unknown classification
scores above "public", and an incomplete intake adds to the score.

## Consequences

Vague requests get longer questionnaires, pushing the cost of vagueness back
to the requester. Some vendors are over-tiered until clarified.

## Enforced by

- M3, the input to scoring: `VendorFacts` (`src/countersign/extraction/facts.py`)
  makes every unknown explicit and computes the `missing` list from the
  fields, so no extractor can claim completeness. Tests:
  `test_empty_facts_are_all_unknown`, `test_an_extractor_cannot_claim_completeness`,
  `test_conflicting_hosting_is_unknown`.
- M4: unknown data scores like confidential, unknown access like write,
  unknown hosting like vendor cloud, an unnamed vendor adds points, and each
  missing field adds points and a clarifying question to the requester.
  Tests: `test_unknown_classification_scores_above_public`,
  `test_unknown_access_and_hosting_are_not_scored_as_safe`,
  `test_incomplete_intake_raises_score`, `test_a_vague_request_is_critical`,
  `test_every_missing_field_gets_a_clarifying_question`.

## Known gaps

None yet.
