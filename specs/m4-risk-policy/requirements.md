# M4: Risk policy and questionnaires - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-P4, JD-S2, JD-R1, JD-R6
- **Related ADRs:** ADR-0005, ADR-0007

## Problem

M3 turns an email into facts. Security still has to decide how risky the
vendor is and what to ask it. If a model decided, a reviewer asking "why is
this Critical?" would get no rule to point at, and the same request could get
a different tier tomorrow (ADR-0005). If silence counted as safety, the
vaguest requests would get the lightest review (ADR-0007). And the previous
prototype sent every question to every vendor, LOW included, which wastes the
vendor's time and buries the questions that matter.

The posting asks for questionnaire generation (JD-S2) and validated
questionnaire logic (JD-R1) in a compliance setting (JD-P4).

## Requirements

### M4-REQ-01: Deterministic scoring

WHEN facts are assessed THE SYSTEM SHALL compute the score and tier with a
fixed rule set in code, with no model involved.

- **M4-REQ-01a** The same facts always give the same assessment.
- **M4-REQ-01b** Scoring is a pure function of the facts and the policy.

### M4-REQ-02: A rationale that names every signal (ADR-0005)

- **M4-REQ-02a** Every signal that added points appears in the rationale with
  its value and points.
- **M4-REQ-02b** The points in the rationale add up to the score.
- **M4-REQ-02c** Every floor rule that raised the tier is named.

### M4-REQ-03: Unknown is risky (ADR-0007)

- **M4-REQ-03a** An unknown data classification scores above public and
  above internal.
- **M4-REQ-03b** Unknown system access scores above none and above read;
  unknown hosting scores at least as high as either known value.
- **M4-REQ-03c** Each missing field adds to the score, so the same facts with
  one more field missing never score lower.

### M4-REQ-04: Tiers and floors

- **M4-REQ-04a** Four tiers, LOW, MEDIUM, HIGH and CRITICAL, from fixed score
  boundaries, tested at each edge.
- **M4-REQ-04b** Floors override a low score: admin access is at least HIGH;
  health data with write or admin access is CRITICAL.

### M4-REQ-05: Questionnaires scaled to the tier

WHEN an assessment is made THE SYSTEM SHALL generate a questionnaire whose
length grows with the tier and whose extra questions follow from the facts.

- **M4-REQ-05a** LOW gets the core questions only, plus those the facts
  trigger. It never gets the whole bank.
- **M4-REQ-05b** For the same facts, each higher tier's questionnaire is a
  strict superset of the lower one's.
- **M4-REQ-05c** Facts trigger targeted questions (health data, personal
  data, privileged access, hosting model).
- **M4-REQ-05d** Every missing field adds one clarifying question.
- **M4-REQ-05e** No duplicates; a stable order.

### M4-REQ-06: Versioned, documented policy

- **M4-REQ-06a** Every assessment records the policy version that produced it.
- **M4-REQ-06b** `docs/risk-policy.md` states the weights, boundaries and
  floors, and a test fails if it disagrees with the code.

### M4-REQ-07: Stored and guarded

- **M4-REQ-07a** Assessments are insert-only history, like extractions.
- **M4-REQ-07b** A `request.assess` permission, held by the agent, guards the
  operation, which assesses the latest extraction and is audited.
- **M4-REQ-07c** Assessing a request with no extraction is refused.

### M4-REQ-08: Sample data (JD-R1)

- **M4-REQ-08a** The tier of each of the twelve sample emails is fixed in a
  test, and spans all four tiers.

## Out of scope

- Sending the questionnaire or reading answers (M5, later).
- Re-tiering from questionnaire answers ("closing the loop", later).
- Weights learned from data. The weights are policy judgements, written down
  and reviewable, not fitted.

## Invariants touched

- **ADR-0005** enforced here (REQ-01, REQ-02).
- **ADR-0007** enforced here (REQ-03).
- **ADR-0003, ADR-0004**: assessments are never updated, and each is audited.
