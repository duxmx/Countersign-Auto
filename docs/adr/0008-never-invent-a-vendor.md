# ADR-0008: The extractor never invents a vendor name

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-P1, JD-R1

## Context

A language model asked for a vendor name will often produce a plausible one.
A wrong name attaches a risk assessment and a ticket to the wrong company. The
previous prototype relied on the prompt alone to prevent this on its model
path.

## Decision

When the email does not name a vendor, the output is `UNKNOWN` with
`vendor_name` listed as missing. This is checked in code, not only asked for
in the prompt: a vendor name returned by the model that does not appear in
the email text is replaced with `UNKNOWN` and flagged.

## Consequences

Vague emails produce incomplete requests that need human follow-up; with
ADR-0007 they also score higher, so they are not waved through. A vendor
written differently in the email than in the model's answer (an abbreviation,
a legal suffix) is flagged for a human rather than guessed.

## Enforced by

- M3: `enforce_vendor_grounding` (`src/countersign/extraction/grounding.py`)
  requires the name to appear in the email, case-folded, whitespace-collapsed
  and on word boundaries. `extract_email` applies it to every extractor's
  output, and the rejected name is stored and audited. Tests:
  `test_invented_vendor_is_replaced_with_unknown`,
  `test_near_misses_are_not_accepted`,
  `test_invented_vendor_is_caught_in_the_pipeline` (stubbed model answer),
  `test_vague_email_refuses_to_guess_a_vendor`,
  `test_operation_enforces_grounding`.

## Known gaps

- Grounding proves the name occurs in the email, not that it is the vendor.
  An email naming two companies could yield the wrong one of them.
- Only the vendor name is grounded. A wrong but confident data category from
  the model is not caught here.
- The model path is tested against a stubbed client only.
