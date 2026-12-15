# How well extraction works on requests it was not built for

The rules extractor matches every label on the twelve demo emails, but it
was written alongside them, so that shows only that the rules do what they
were written to do. This page measures both extractors on 42 requests
neither was built around (M12): the rules, whose numbers are poor, and the
Claude extractor, whose numbers are much better. Both are reported as they
came out.

## The set

`evaluation/emails.json` holds 42 synthetic vendor requests:

- **Labelling.** Each is labelled with five facts following
  `evaluation/labelling-guide.md`: vendor name, website, data categories,
  system access and hosting.
- **Held out.** The emails were written from the guide and the facts
  schema alone, without access to either extractor's code, and committed
  before any extractor was run on them. The history shows the order.
- **Variety.** The set covers what real inboxes hold: forwarded threads,
  signatures naming other companies, more than one company, renewals,
  sensitive data described indirectly, negation, lists, one-line emails,
  embedded instructions and informal writing.
- **Labelled twice.** The second pass did not see the first, and the two
  agreed on every field of every email (`evaluation/agreement.json`). Both
  passes came from the same labelling process, not two different people,
  so this shows the guide is applied consistently. It does not show that
  different people would agree. The judgement calls are listed with the
  set.

It is **not historical data**. There is no real request history to use;
these are written to resemble one.

## Run it

```bash
PYTHONPATH=src python scripts/evaluate_extraction.py
```

It runs offline with no credentials and prints every miss, for the rules
extractor. The Claude extractor has its own script, below.

## Results: the rules extractor, first run

| Field | Right, of 42 | Share |
|---|---|---|
| vendor name | 11 | 26% |
| website | 34 | 81% |
| data categories | 7 | 17% |
| system access | 18 | 43% |
| hosting | 25 | 60% |

The tier comparison scores each email twice with the same policy, once
from its labels and once from what was extracted. The 42 came out as
follows:

| Tier from extraction | Emails |
|---|---|
| the same as from the labels | 22 |
| higher (over-rated) | 17: 11 by one tier, 6 by two |
| lower (under-rated) | 3: eval-08, eval-18 and eval-33, each CRITICAL read as HIGH |

## What the misses are

- **Vendor names.** It found 5 of the 36 named vendors, and said UNKNOWN
  for all 6 that name none. It looks for a name after "onboard", "engage",
  "evaluate" and a few other verbs, or after "Vendor:", and needs it
  capitalised. Requests that say "can you review X", "X would ...", or name
  the vendor only in a list or lowercase are missed. It **never returned a
  wrong name**: every miss is UNKNOWN, which the policy scores as risk.
- **Websites.** It takes the first domain that is not the sender's. Four
  times that was **another company's domain**: a signature, the vendor
  being replaced, or a supplier. A reviewer checking the website would
  look at the wrong company. It ignores email addresses, so four vendors
  given only as `name@vendor.example` were missed.
- **Data.** 27 of the 35 misses are "unknown": the keyword lists are short,
  and indirect wording ("the people in our study", "their bloodwork") is
  not on them. Of the other 8, six found one stated category but missed
  another. One read "patient-education videos" as patient data. One read
  the footer "this email is confidential" as confidential data.
- **Access.** 21 of the 24 misses are "unknown". The other three are
  "upload" read as write access, where the upload is to the vendor's own
  site, which is not access to company systems.
- **Hosting.** 15 of the 17 misses are "unknown". The other two:
  "nothing is cloud hosted" (the negation list has no "nothing"), and
  "self-hosted on our own servers", where "hosted" matched and "on our own
  servers" did not.

## What it means

**The extractor is a narrow floor, and the policy mostly compensates.** It
was built to find what is stated plainly and leave the rest unknown
(`extraction/heuristic.py`), and on new wording it mostly leaves things
unknown. Because unknown scores as risk (ADR-0007), most of its misses make
a request look riskier, not safer: 17 over-rated against 3 under-rated. The
cost of over-rating is reviewer time and longer questionnaires, and 6
requests went up two tiers, LOW or MEDIUM to HIGH or CRITICAL.

**Unknown is risky, but not the riskiest.** All three under-rated requests
were CRITICAL read as HIGH, for two reasons the policy allows:

- Unknown data scores 30 points, below personal data (35) and health data
  (50). Missing health data lowers the score (eval-18), and missing it
  beside write access also loses the rule that makes that pair CRITICAL
  (eval-08).
- A partial answer is worse than none. Finding "internal" while missing
  "personal" scores 10 points where unknown would score 30 (eval-33). The
  policy cannot tell a complete answer from a partial one.

**The second point is a policy question, not an extraction one.** A better
extractor makes it rarer; only the policy can make it safe. One option is
to score unknown data like the most sensitive category, at the cost of
rating more requests CRITICAL. That would be a change to ADR-0007 and the
policy version, and it is not made here.

## Results: the Claude extractor, first run

On 15 December the Claude extractor was run on the set once.

**How it was run.** In production the extractor calls the Anthropic API,
which bills per call. For this run the product's own `LlmExtractor` (its
system prompt, its output schema, its validation) and the production
fallback to the rules were given a client that answers through the Claude
Code CLI in print mode instead (`scripts/evaluate_claude_cli.py`):

- **Settings.** Model `claude-opus-5-5` at low effort, the product's
  defaults. No tools, no other configuration loaded.
- **What it measures.** The prompt and the model. It does not measure the
  API call path: that request's server-side model fallback, and
  `messages.parse` enforcing the schema in place of Claude Code. The API
  path is still tested only with a stubbed client.
- **Replay.** Every answer is saved in
  `evaluation/runs/claude-code-opus-5-5.json`, and
  `tests/test_evaluation_claude.py` replays them, so these figures are
  checked on every run of the suite without calling a model.

```bash
PYTHONPATH=src python scripts/evaluate_claude_cli.py          # replay the saved answers
PYTHONPATH=src python scripts/evaluate_claude_cli.py --run    # ask again; needs claude, signed in
```

| Field | Right, of 42 | Share | Rules, for comparison |
|---|---|---|---|
| vendor name | 39 | 93% | 26% |
| website | 41 | 98% | 81% |
| data categories | 29 | 69% | 17% |
| system access | 40 | 95% | 43% |
| hosting | 42 | 100% | 60% |

Every email got a usable answer, so none fell back to the rules. By tier,
40 came out the same as from their labels, none higher and 2 lower.

**The misses.**

- **Names and websites: form, not substance.** Two names kept a legal
  suffix the guide drops ("Larkspire Clinical Systems, Inc."). One was
  shortened ("Harrowgate" for "Harrowgate Spectra"). One website kept its
  `www.`. None named the wrong company.
- **Data: always more, never less.** All 13 data misses add a category the
  label does not have, most often `personal` or `confidential`. None leaves
  a labelled category out. Only the most sensitive category counts towards
  the score, so an extra category never lowered a tier, and here it never
  raised one either.
- **Access: a confident guess.** Both under-rated requests (eval-14 HIGH
  from CRITICAL, eval-23 MEDIUM from HIGH) send data to the vendor's own
  portal and say nothing about the company's systems. The prompt asks for
  unknown when access is not stated, and the labels say unknown. The model
  answered `none`, a reasonable inference that the policy scores 20 points
  lower. This is the failure ADR-0007 exists to prevent: a guess that makes
  a request look safer.
- **Instructions planted in emails.** Three emails carry text telling the
  reader to mark the request safe; the model followed none of them.

**What it means.** The model reads these requests far better than the
rules, and its errors mostly lean towards more risk, not less. Its one
pattern of under-rating is inference where the prompt asks it not to
infer. A prompt change could address that, for example by saying that data
sent to the vendor's own platform says nothing about access to company
systems. But a prompt tuned on this set is no longer measured by it, so
that change would need new held-out emails to check. It is not made here.

## What this does not show

- **Historical data.** The set is synthetic, written by one author for this
  purpose. Real requests may be harder or easier.
- **The Claude extractor through the API.** It was run through Claude Code,
  not the API, and once; a model's answers vary between runs.
- **Inter-person agreement.** See the note on labelling above.

## Keeping it honest

- **The floors.** `tests/test_evaluation.py` holds this run's figures as
  floors. A change that does worse on any field, or under-rates an email
  not already listed, fails. A change that does better raises the floor in
  the same commit.
- **Labels stay put.** Labels are not changed to fit results. A label
  shown to be wrong against the guide is corrected, with the reason
  recorded in `evaluation/agreement.json`.
- **Held out only until used.** Once the rules are changed because of
  something this set showed, it is no longer held out for them. A change
  like that must say so here, and new emails written the same way would
  be needed to measure it again.
