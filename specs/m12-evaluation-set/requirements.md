# M12: A held-out evaluation set - Requirements

- **Status:** Shipped (frozen)
- **Traces to:** JD-R1, JD-P1
- **Related ADRs:** ADR-0005, ADR-0007, ADR-0008

## Problem

Extraction is checked against twelve labelled emails
(`src/countersign/demo/sample_emails.json`, M3-REQ-07). They were written
alongside the rules extractor, and it matches every label by design
(M3-REQ-07b). That shows the rules do what they were written to do; it
says nothing about how they do on requests nobody tuned them for. Twelve
is also too few to give an accuracy figure any meaning.

The posting asks for extraction and questionnaire logic to be validated
against historical sample data. There is no real request history to use,
so the honest substitute is a larger synthetic set written independently
of the extractor and kept out of its development, with the results
reported as they are, misses included.

## Requirements

### M12-REQ-01: The set

- **M12-REQ-01a** At least 40 synthetic vendor requests, none of them the
  demo's twelve. Every company is fictional and every domain uses the
  reserved `.example` suffix.
- **M12-REQ-01b** Each is labelled with the five facts the demo labels
  (vendor name, website, data categories, system access, hosting),
  following a written labelling guide committed before the set.
- **M12-REQ-01c** The set varies what real requests vary: forwarded
  threads and quoted replies, signatures naming other companies, more than
  one company mentioned, renewals, indirect wording for sensitive data,
  negation, lists, terse and long emails. The guide lists the variations
  asked for.
- **M12-REQ-01d** The emails and labels are written from the guide and
  the schema alone, without access to the extractors' code, and committed
  before any extractor is run on them, so the history shows the set was
  not fitted to the results.

### M12-REQ-02: The labels are checked

- **M12-REQ-02a** Every email is labelled a second time from the guide,
  without sight of the first labels. Agreement per field is recorded, with
  what it can and cannot show.
- **M12-REQ-02b** Each disagreement is settled against the guide, and the
  settled label and the reason are recorded with the set.

### M12-REQ-03: The evaluation

- **M12-REQ-03a** An evaluation runs any extractor over the set through
  `extract_email`, so ADR-0008 grounding applies, and reports accuracy per
  field and the emails each field missed.
- **M12-REQ-03b** It scores each email twice with the risk policy: from
  the labelled facts and from the extracted ones, and reports the emails
  whose tier differs, split into under-rated (extracted tier lower) and
  over-rated. An under-rated request is the costly error (ADR-0007).
- **M12-REQ-03c** It runs with no credentials and no network. The Claude
  extractor is not run on the set (no paid calls); the evaluation accepts
  it and is tested with a stub.

### M12-REQ-04: The results are kept honest

- **M12-REQ-04a** Tests fail if the rules extractor's accuracy on any field,
  or its count of under-rated emails, gets worse than the recorded figure.
- **M12-REQ-04b** On every email, a vendor name the pipeline returns
  appears in the email (ADR-0008).
- **M12-REQ-04c** The figures, the misses and what they mean are written
  up in `docs/evaluation.md`. Labels are not changed to fit results; a
  label shown to be wrong against the guide is corrected with the reason
  recorded.
- **M12-REQ-04d** A fix to an extractor prompted by the set is its own
  change, and the write-up says the set is then no longer held out for
  that extractor.
