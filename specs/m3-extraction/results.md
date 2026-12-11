# M3: Extraction - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M3-REQ-01 One schema | yes | `extraction/facts.py`; `test_empty_facts_are_all_unknown`, `test_an_extractor_cannot_claim_completeness`, `test_facts_survive_a_round_trip`, `test_extra_fields_are_rejected` |
| M3-REQ-02 Heuristic extractor | yes | `extraction/heuristic.py`; `test_negation_stays_in_its_sentence`, `test_negation_after_the_keyword_does_not_cancel_it`, `test_same_input_same_output` |
| M3-REQ-03 LLM extractor | yes, stubbed client only | `extraction/llm.py`; request shape, delimiting, refusal, truncation, empty parse and answering-model tests in `tests/test_extraction_llm.py` |
| M3-REQ-04 Never invent a vendor | yes | `extraction/grounding.py`, applied in `extract_email`; `test_invented_vendor_is_caught_in_the_pipeline`, `test_near_misses_are_not_accepted`, `test_operation_enforces_grounding` |
| M3-REQ-05 Narrow fallback | yes | `FallbackExtractor`; `test_llm_failure_falls_back_with_a_reason` (API error, refusal, invalid output), `test_our_own_bug_is_not_hidden` (TypeError, KeyError, AttributeError) |
| M3-REQ-06 Zero credentials | yes | `ANTHROPIC_API_KEY` in `CREDENTIAL_ENV_VARS`; `test_no_key_means_no_client`, `test_key_is_passed_to_the_client_explicitly`, `test_key_is_not_in_repr`. The suite also passes with a fake key exported in the shell |
| M3-REQ-07 Sample data | yes | `tests/data/sample_emails.json` (12 emails); `test_heuristic_matches_every_label` |
| M3-REQ-08 Stored and guarded | yes | migration 0003, `extraction/store.py`, `operations.extract`; storage tests and the M2 operation matrix, which now covers `extract` |

Suite: 225 passed, none skipped. M0's per-credential test, skipped since M0
for want of a credential, now runs. A fresh clone from GitHub passes
`pytest`, `ruff check` and `ruff format --check`. CI on the branch head: lint, test (Python 3.11) and test (Python 3.13) all green.

## Where the plan changed, and why

- **A supplied `missing` list must agree, rather than be refused.** The plan
  said `missing` is never supplied. That broke reading a stored result back,
  which carries its list. The rule became: a supplied list must equal the
  computed one, and an empty list counts as none. An extractor still cannot
  claim completeness.
- **Grounding requires word boundaries.** A plain substring test accepted
  "Acme Lab" and even "Ac" inside "Acme Labs". Both are now rejected.
- **`EmailText` and `store.py` were added.** The design had no type for the
  input or a home for storage; storage lives with extraction, not in `db/`,
  so the data layer does not import the extraction package.
- **The extractor runs outside the write transaction**, a detail the design
  did not state: a model call must not hold SQLite's write lock.

## What was learned

- The SDK finds credentials on its own, from places other than the
  environment variable. "No key, no live call" had to be built (no client
  without our variable, key passed explicitly), not assumed.
- All twelve labels matched on the first run, which called for checking the
  actual outputs by hand rather than trusting the green tick. They were real,
  but the rules were written alongside the labels, so the result shows the
  rules cover these cases, not that they generalize.
- Labels must state the truth even where the rules might miss it. The
  prompt-injection email's label is health data only, despite the email
  claiming "public data only"; the keyword list was narrowed so that the
  injected phrase does not register as a category.

## Known gaps carried forward

- **The Claude extractor has never run against the live API** in this
  project's checks; tests use a stubbed client. Its accuracy on the sample
  set is unmeasured. JD-P1 stays partial until it is.
- The `LlmFacts` JSON schema has not been confirmed as accepted by the API's
  structured outputs.
- Grounding covers the vendor name only, and proves presence, not role: an
  email naming two companies could yield the wrong one (ADR-0008).
- Prompt injection is reduced (delimiting, instruction, grounding), not
  eliminated. An email body containing `</email>` is not escaped.
- The heuristic rules are narrow and tuned on the same twelve emails they are
  tested against.
- Failed extractions and fallbacks are recorded on the result but not yet
  logged; logging is M5.
