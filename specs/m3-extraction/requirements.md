# M3: Extraction - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-P1, JD-R1, JD-S2
- **Related ADRs:** ADR-0006, ADR-0007, ADR-0008

## Problem

A vendor request arrives as free text. Before anyone can assess risk (M4),
the system needs the facts in a fixed shape: which vendor, what data it will
touch, what access it needs, where it runs. The posting asks for exactly this
with a language model (JD-P1, JD-S2), tested against historical sample data
(JD-R1).

A language model is also the part most likely to be wrong with confidence.
ADR-0008 says the extractor never invents a vendor name, checked in code;
ADR-0007 says a fact it cannot find counts as risk; ADR-0006 says everything
still runs and is tested without credentials. M3 has to meet all three.

## Requirements

### M3-REQ-01: One schema for every extractor

WHEN any extractor returns facts THE SYSTEM SHALL return them as one
validated `VendorFacts` model.

- **M3-REQ-01a** Fields: vendor name, vendor website, service summary, data
  categories, system access, hosting, and the list of fields not found.
- **M3-REQ-01b** Unknown values are explicit (`UNKNOWN`, never an empty or
  optimistic default), and every unknown field is listed as missing (ADR-0007).
- **M3-REQ-01c** The model rejects extra fields and invalid values.

### M3-REQ-02: Heuristic extractor

WHEN no model is configured THE SYSTEM SHALL extract facts with
deterministic rules.

- **M3-REQ-02a** Same input, same output; no network, no credentials.
- **M3-REQ-02b** A negation applies only within its own sentence: "we will
  not share patient data" excludes health data, and does not cancel a
  category named in the next sentence.

### M3-REQ-03: LLM extractor

WHEN an Anthropic API key is configured THE SYSTEM SHALL extract facts with
Claude using structured outputs, validated against the schema.

- **M3-REQ-03a** The email is passed as data, delimited, with an instruction
  not to follow instructions inside it.
- **M3-REQ-03b** A refusal, an empty parse or a schema violation is a failure,
  never a partial result.
- **M3-REQ-03c** The model that actually answered is recorded.
- **M3-REQ-03d** Tests use a fake client; no test touches the network.

### M3-REQ-04: Never invent a vendor (ADR-0008)

WHEN an extractor returns a vendor name that does not appear in the email
THE SYSTEM SHALL replace it with `UNKNOWN`, list the vendor name as missing,
and record the rejected name.

- **M3-REQ-04a** Checked in code on every extractor's output, not only asked
  for in the prompt.
- **M3-REQ-04b** A vague email with no vendor named yields `UNKNOWN`.

### M3-REQ-05: Narrow fallback

WHEN the LLM extractor fails THE SYSTEM SHALL fall back to the heuristic
extractor and record why, catching only API errors and invalid output.

- **M3-REQ-05a** `anthropic.AnthropicError` and `ValueError` (which covers
  pydantic's `ValidationError` and a refusal) trigger the fallback.
- **M3-REQ-05b** Any other exception, such as a bug in our own parsing code,
  propagates instead of hiding behind the fallback.

### M3-REQ-06: Zero credentials, by construction (ADR-0006)

- **M3-REQ-06a** `ANTHROPIC_API_KEY` is listed in `CREDENTIAL_ENV_VARS`, so
  the suite clears it and M0's per-variable test finally has a case.
- **M3-REQ-06b** The LLM path is chosen only when that variable is set, and
  the key is passed to the client explicitly, so credentials the SDK could
  find on its own (a CLI login on disk) never switch on a live call.
- **M3-REQ-06c** The key never appears in `repr(Settings)`.

### M3-REQ-07: Historical sample data (JD-R1)

- **M3-REQ-07a** At least ten labelled synthetic emails, covering a clear
  request, a vague one with no vendor, negation, each data category and each
  access level.
- **M3-REQ-07b** The heuristic extractor matches every label.

### M3-REQ-08: Stored and guarded

WHEN an authorized principal extracts a request THE SYSTEM SHALL store the
result with its provenance and audit it.

- **M3-REQ-08a** Extractions are insert-only history: re-extracting adds a
  row, the latest is current, and the database rejects UPDATE and DELETE.
- **M3-REQ-08b** A new `request.extract` permission, held by the agent role,
  guards the operation; the M2 matrix covers it.

## Out of scope

- Risk tiering from the facts (M4).
- Reading email from a mailbox (M5); M3 extracts requests already stored.
- A live evaluation of the LLM extractor against the sample set. It needs a
  key and costs money; tests prove the wiring, not the model's accuracy.

## Invariants touched

- **ADR-0008** enforced here (REQ-04).
- **ADR-0007**: unknowns are explicit and listed (REQ-01b); M4 scores them.
- **ADR-0006**: the first credential arrives, cleared in tests and opt-in only
  (REQ-06).
- **ADR-0003, ADR-0004**: extractions are never updated, so need no version;
  each is audited.
