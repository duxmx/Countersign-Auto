# M4: Risk policy and questionnaires - Design

- **Status:** Shipped (frozen)
- **Implements:** M4-REQ-01 to M4-REQ-08

## Approach

**Layout.**

```
src/countersign/risk/
  __init__.py
  policy.py          weights, boundaries, floors, POLICY_VERSION, assess()
  questionnaire.py   the question bank and build_questionnaire()
  store.py           record_assessment(), latest_assessment()
src/countersign/db/migrations/0004_assessments.sql
docs/risk-policy.md  the policy in prose and tables
```

**Scoring.** The score is a sum of signals, each from one field:

| Signal | Values and points |
|---|---|
| Data (most sensitive category counts) | public 0, internal 10, confidential 30, **unknown 30**, personal 35, health 50 |
| System access | none 0, read 10, **unknown 20**, write 20, admin 35 |
| Hosting | on_premises 5, vendor_cloud 10, **unknown 10** |
| Vendor not identified | 10 |
| Incomplete intake | 3 per missing field |

Unknown data scores like confidential: assume sensitive until told otherwise.
The most sensitive category counts rather than the sum, so listing more
categories never lowers a score and one health record is not outweighed by
three kinds of public data.

**Tiers.** LOW below 25, MEDIUM 25 to 49, HIGH 50 to 79, CRITICAL 80 and
above. **Floors**, applied after the score: admin access is at least HIGH;
health data with write or admin access is CRITICAL.

**Assessment.** `assess(facts) -> Assessment` (pydantic, frozen): `score`,
`tier`, `signals` (name, value, points, reason, only those with points),
`floors` (names of floor rules that raised the tier), `policy_version`.

**Questionnaire.** A bank of questions, each with an id, text, and either a
minimum tier or a trigger on the facts. `build_questionnaire(facts, tier)`
returns core questions for the tier and every lower tier, then triggered
questions, then one clarifying question per missing field, deduplicated by id
and ordered by section and id.

**Storage and operation.** Migration 0004 adds `assessments` (insert-only,
triggers as on extractions): request, the extraction it used, policy version,
score, tier, rationale JSON, questionnaire JSON. `operations.assess(conn,
principal, request_id)` requires `request.assess`, reads the latest
extraction, refuses if there is none, stores and audits.

**Policy document.** `docs/risk-policy.md` holds the weight, boundary and
floor tables. A test parses its tables and compares them with the code, so
the document cannot drift.

## Decisions

- **Additive score plus floors.** A sum is easy to explain line by line;
  floors catch combinations a sum can understate (admin access to anything).
- **Unknown weighted like confidential.** High enough that vagueness costs
  the requester; not so high that every vague request is CRITICAL on data
  alone.
- **The incomplete-intake penalty counts every missing field**, including
  those already scored as unknown. ADR-0007 names both effects, and counting
  them separately keeps each rule simple to state.
- **Policy version in every assessment**, so a changed weight never silently
  rewrites the meaning of an old tier.

## Alternatives considered

| Option | Why not |
|---|---|
| Model assigns the tier | ADR-0005 |
| Sum of all data categories | Rewards listing harmless categories; one health record should dominate |
| Multiplicative score (likelihood times impact) | Harder to explain per line; no data to calibrate it |
| Whole bank for every tier | The previous prototype's bug |
| Weights in a config file | Changing risk policy should take a reviewed pull request, as with permissions |

## Risks and open questions

- **The weights are judgement, not calibration.** They produce a sensible
  spread on the sample set; a real security team would set them. The policy
  document says so.
- **Tiers depend on extraction quality.** A wrong confident category from
  M3 gives a wrong tier; unknowns are handled, mistakes are not.

## Verification

| Requirement | How it is shown |
|---|---|
| M4-REQ-01 | determinism and purity tests |
| M4-REQ-02 | `test_rationale_names_every_contributing_signal`, points sum test |
| M4-REQ-03 | `test_unknown_classification_scores_above_public`, `test_incomplete_intake_raises_score` |
| M4-REQ-04 | boundary tests at 24/25, 49/50, 79/80; floor tests |
| M4-REQ-05 | `test_low_tier_does_not_get_every_question`, superset test over tiers, trigger and clarification tests |
| M4-REQ-06 | `test_policy_document_matches_the_code` |
| M4-REQ-07 | storage, trigger and operation-matrix tests |
| M4-REQ-08 | `test_sample_emails_get_their_expected_tiers` |
