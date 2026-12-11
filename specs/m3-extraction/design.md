# M3: Extraction - Design

- **Status:** Shipped (frozen)
- **Implements:** M3-REQ-01 to M3-REQ-08

## Approach

**Layout.**

```
src/countersign/extraction/
  __init__.py
  facts.py       VendorFacts, enums, Extraction (facts plus provenance)
  grounding.py   enforce_vendor_grounding()       ADR-0008
  heuristic.py   HeuristicExtractor
  llm.py         LlmExtractor (Claude, structured outputs)
  pipeline.py    FallbackExtractor, build_extractor(settings)
src/countersign/db/migrations/0003_extractions.sql
src/countersign/db/extractions.py   record_extraction(), latest_extraction()
tests/data/sample_emails.json       labelled synthetic emails
```

**Schema.** `VendorFacts` (pydantic, `extra="forbid"`):

| Field | Type | Unknown value |
|---|---|---|
| `vendor_name` | str | `"UNKNOWN"` |
| `vendor_website` | str or null | null |
| `service_summary` | str or null | null |
| `data_categories` | list of `public`, `internal`, `confidential`, `personal`, `health`, `unknown` | `["unknown"]` |
| `system_access` | `none`, `read`, `write`, `admin`, `unknown` | `unknown` |
| `hosting` | `vendor_cloud`, `on_premises`, `unknown` | `unknown` |
| `missing` | sorted list of field names | computed, never supplied by an extractor |

`missing` is computed by a validator from the other fields, so no extractor
can claim completeness it does not have. `Extraction` wraps the facts with
`extractor` (`heuristic` or `llm`), `model`, `fallback_reason` and
`rejected_vendor_name`.

**Grounding (ADR-0008).** `enforce_vendor_grounding(facts, text)` compares
the vendor name with the email text after case-folding and collapsing
whitespace. If it is not a substring, the name becomes `UNKNOWN` and the
original is returned for the record. It runs on every extractor's output in
the pipeline, so neither extractor can skip it.

**Heuristic extractor.** Split the text into sentences. Data categories,
access and hosting come from keyword lists matched per sentence; a keyword
preceded by a negation word in the same sentence does not count (REQ-02b).
The vendor name comes from a short list of request phrasings ("onboard X",
"engage X", "Vendor: X") followed by capitalized words. The website is the
first domain in the text that is not the sender's own.

**LLM extractor.** `client.beta.messages.parse(model=..., output_format=LlmFacts, ...)`
with `LlmFacts` matching `VendorFacts` minus `missing`. Defaults: model
`claude-opus-5-5`, effort `low` (a short extraction, not open-ended
reasoning), `max_tokens` 4096. Server-side refusal fallback is on
(`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`), so a
policy decline is retried on another model inside the same call; the model
that answered is read from the response and recorded. A final
`stop_reason == "refusal"` or a missing `parsed_output` raises
`ExtractionFailed`, a `ValueError`. The client is injected, so tests pass a
fake.

The system prompt states the task, that the email is untrusted data inside
`<email>` tags, that instructions in it are not to be followed, and that a
vendor not named in the email is `UNKNOWN`.

**Credentials.** `Settings.anthropic_api_key` reads `ANTHROPIC_API_KEY`
(`repr=False`). `build_extractor(settings)` returns the heuristic extractor
when it is unset; otherwise a `FallbackExtractor(LlmExtractor, Heuristic)`
whose client is built with `anthropic.Anthropic(api_key=...)`. The SDK would
otherwise also resolve a CLI login profile from disk; passing the key
explicitly, and building no client without one, keeps "no key, no live call"
true.

**Fallback.** `FallbackExtractor` catches exactly
`(anthropic.AnthropicError, ValueError)` from the primary, records
`type(exc).__name__: message` as `fallback_reason`, and runs the heuristic.

**Storage.** Migration 0003 adds `extractions` (`request_id`, `extractor`,
`model`, `facts` JSON, `fallback_reason`, `rejected_vendor_name`,
`created_at`), indexed on `(request_id, id)`, with UPDATE and DELETE
triggers as on the audit log. `operations.extract(conn, principal, request_id, extractor)`
requires `request.extract`, stores the result and audits it.

## Decisions

- **The schema computes `missing`.** If an extractor supplied it, a model
  could declare itself complete. Deriving it from the fields makes ADR-0007's
  input a fact about the data.
- **Grounding runs in the pipeline, not in each extractor**, so a new
  extractor cannot forget it.
- **Explicit key only.** Ignoring disk credentials is deliberate: a developer
  logged in with the CLI must not get live calls from `pytest` or from a
  demo they thought was offline.
- **Structured outputs over tool use.** `parse()` validates against the
  pydantic model directly; a forced tool call is not available on the
  default model anyway.
- **Extractions are immutable history.** Re-running an extraction (say, after
  a key is added) keeps the earlier result, so a reviewer can see what each
  extractor said.

## Alternatives considered

| Option | Why not |
|---|---|
| LLM only | Breaks ADR-0006 and leaves no answer when the API is down |
| Catch `Exception` in the fallback | Hides our own bugs behind a quieter result; the previous prototype's lesson |
| Fuzzy vendor matching for grounding | Lets a near-miss invention through; an exact substring is strict and explainable |
| Store the latest extraction on the request row | Needs an UPDATE, loses history, and mixes provenance into the request |

## Risks and open questions

- **The LLM path is untested against the live API.** Tests use a fake client
  shaped like the SDK's response. A live run needs a key and is out of scope;
  the README and docstrings will say so.
- **Grounding covers the vendor name only.** The model could still misread a
  data category. M4 treats unknown as risky, but a wrong confident category
  is not caught here. Recorded as a known gap.
- **Prompt injection.** An email can try to steer the model. Delimiting and
  the instruction reduce it; grounding stops the most damaging case (an
  invented vendor). It is not eliminated.
- **Heuristic coverage is narrow** by design; it is a floor, not a rival.

## Verification

| Requirement | How it is shown |
|---|---|
| M3-REQ-01 | `test_missing_is_computed_from_the_fields`, `test_extra_fields_are_rejected` |
| M3-REQ-02 | `test_negation_stays_in_its_sentence`, determinism test |
| M3-REQ-03 | fake-client tests: request shape, refusal, empty parse, model recorded |
| M3-REQ-04 | `test_invented_vendor_is_replaced_with_unknown`, `test_vague_email_refuses_to_guess_a_vendor` |
| M3-REQ-05 | `test_api_error_falls_back`, `test_invalid_output_falls_back`, `test_our_own_bug_is_not_hidden` |
| M3-REQ-06 | `test_exported_credentials_are_ignored[ANTHROPIC_API_KEY]`, `test_no_key_means_no_client`, `test_key_is_not_in_repr` |
| M3-REQ-07 | `test_heuristic_matches_every_label` over `tests/data/sample_emails.json` |
| M3-REQ-08 | extraction storage and trigger tests, the M2 operation matrix |
