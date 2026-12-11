# M4: Risk policy and questionnaires - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M4-REQ-01 Deterministic scoring | yes | `risk/policy.py`; `test_same_facts_same_assessment`, `test_most_sensitive_category_counts` |
| M4-REQ-02 Rationale names every signal | yes | `test_rationale_names_every_contributing_signal`, `test_zero_point_signals_are_left_out`, floor-naming tests |
| M4-REQ-03 Unknown is risky | yes | `test_unknown_classification_scores_above_public`, `test_unknown_access_and_hosting_are_not_scored_as_safe`, `test_incomplete_intake_raises_score`, `test_unnamed_vendor_raises_score` |
| M4-REQ-04 Tiers and floors | yes | `test_tier_boundaries` (24/25, 49/50, 79/80), `test_admin_access_is_at_least_high`, `test_health_data_with_write_access_is_critical` |
| M4-REQ-05 Questionnaires scaled to tier | yes | `risk/questionnaire.py`; `test_low_tier_does_not_get_every_question`, `test_each_tier_asks_strictly_more`, trigger and clarification tests |
| M4-REQ-06 Versioned, documented policy | yes | `POLICY_VERSION` stored with every assessment; `docs/risk-policy.md` and `test_policy_document_matches_the_code`, with a control |
| M4-REQ-07 Stored and guarded | yes | migration 0004, `risk/store.py`, `operations.assess`; storage tests and the operation matrix, which now covers `assess` |
| M4-REQ-08 Sample data | yes | `test_sample_emails_get_their_expected_tiers`: all twelve match hand-computed scores and tiers, spanning all four tiers |

Suite: 287 passed, none skipped, and none with warnings treated as errors.
A fresh clone from GitHub passes `pytest`, `ruff check` and
`ruff format --check`. CI on the branch head: lint, test (Python 3.11) and
test (Python 3.13) all green.

## Where the plan changed, and why

- **Each question records its audience.** The design had one list of
  questions. A clarifying question about a missing field, such as "which
  company do you want to engage?", is for the requester, who left it out, not
  the vendor. Questions now say which.
- **The health-and-admin floor is redundant at today's weights.** Writing
  its test showed that health data with admin access reaches CRITICAL on
  score alone. The floor stays as a guard against a weight being lowered,
  and the policy document says so. The test for the other floor uses a case
  where the score alone would be HIGH.
- **A small accessor was added to the M3 store** (`latest_extraction_with_id`)
  so an assessment can cite the extraction it scored.

## What was learned

- Expected values worked out by hand, from the document rather than the
  code, are what make a sample test meaningful. All twelve agreed with the
  code on the first run; a disagreement would have meant a bug in one or the
  other, and it would have been worth finding out which.
- A test that a floor "applies" can pass for the wrong reason, when the
  score already reached the tier. The tests now assert the score is below
  the threshold first.
- A document checked by a test needs a control, or a broken parser passes
  silently.

## Known gaps carried forward

- The weights are judgement, not calibrated against real incidents (ADR-0005
  known gaps; the policy document says so).
- A tier is only as good as the extracted facts; a wrong confident category
  gives a wrong tier.
- The sample data is synthetic, not historical, so JD-R1 stays partial.
- Questionnaires are generated, not yet sent, and answers do not yet re-tier
  a vendor (M5 and later).
