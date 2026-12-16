# How well extraction works on requests it was not built for

The rules extractor matches every label on the twelve demo emails, but I
wrote it alongside them, so that shows only that the rules do what I wrote
them to do. On this page I measure both extractors on requests neither was
built around (M12): a first set of 42, and two later batches of 20, each
made to measure a change. The rules' numbers are poor and the Claude
extractor's much better. I report both as they came out.

## The set

`evaluation/emails.json` holds 42 synthetic vendor requests:

- **Labelling.** Each is labelled with five facts following
  `evaluation/labelling-guide.md`: vendor name, website, data categories,
  system access and hosting.
- **Held out.** The emails were written from the guide and the facts
  schema alone, without access to either extractor's code, and I
  committed them before running any extractor on them. The history shows
  the order.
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

It is **not historical data**. I have no real request history to use;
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
extractor makes it rarer; only the policy can make it safe. One option was
to score unknown data like the most sensitive category. I measured it and
did not make it; I changed the rules instead (below).

## Results: the Claude extractor, first run

On 15 December I ran the Claude extractor on the set once.

**How I ran it.** In production the extractor calls the Anthropic API,
which bills per call. For this run I gave the product's own `LlmExtractor`
(its system prompt, its output schema, its validation) and the production
fallback to the rules a client that answers through the Claude Code CLI in
print mode instead (`scripts/evaluate_claude_cli.py`):

- **Settings.** Model `claude-opus-5-5` at low effort, the product's
  defaults. No tools, no other configuration loaded.
- **What it measures.** The prompt and the model. It does not measure the
  API call path: that request's server-side model fallback, and
  `messages.parse` enforcing the schema in place of Claude Code. The API
  path is tested with a stubbed client, and I have now also run it for
  real on all three batches with Haiku (`scripts/evaluate_claude_api.py`,
  billed per call; see the section below).
- **Replay.** Every answer is saved in `evaluation/runs/`, one file per
  set and prompt, with the prompt it was given, and
  `tests/test_evaluation_claude.py` replays them. These figures are checked
  on every run of the suite without calling a model. Saved answers answer
  only the prompt they were given, so a changed prompt cannot pass on old
  answers.

```bash
PYTHONPATH=src python scripts/evaluate_claude_cli.py                  # today's prompt, set one
PYTHONPATH=src python scripts/evaluate_claude_cli.py --as-recorded \
    --answers evaluation/runs/emails-prompt-1.json                    # the first prompt's run
PYTHONPATH=src python scripts/evaluate_claude_cli.py --run \
    --answers evaluation/runs/<new file>.json                         # ask again; needs claude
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
infer. A prompt tuned on this set is no longer measured by it, so I
measured the fix below on new emails.

## The prompt change, measured on a second batch

The prompt's access instruction now adds: data the company sends to the
vendor, or staff logging in to the vendor's own service, is not access to
company systems and says nothing about it, and `none` needs the email to
say so.

**The second batch.** To measure the change, I had a second batch of 20
requests (`evaluation/emails-2.json`) written and labelled the same way as
the first:

- **Focus.** Half of it sends data to the vendor's own platform: five
  emails also state the vendor's access to company systems, and five are
  silent on it.
- **Labelling.** It was labelled twice. Three labels in two emails
  differed and were settled against the guide, with the reasons recorded
  in `evaluation/agreement-2.json`.
- **Order.** I committed the batch first. Then I ran the old prompt on it
  and committed that run. Only then did I change the prompt.

| Field, of 20 | Old prompt | New prompt | Rules |
|---|---|---|---|
| vendor name | 16 | 16 | 3 |
| website | 18 | 18 | 17 |
| data categories | 10 | 11 | 4 |
| system access | 16 | 20 | 9 |
| hosting | 19 | 20 | 11 |
| tier lower than labelled | 4 | 0 | 4 |
| tier higher than labelled | 0 | 1 | 8 |

**Under the old prompt.** On the five silent emails, the old prompt
answered `none` on four, and three of those came out a tier low. The
fourth under-rated request, eval-60, a penetration test, read hosting as
on premises.

**Under the new prompt.** It answered unknown on all five. It also got
eval-60's hosting right, which the change did not address. That is a
reminder that a model's answers vary from run to run. I ran each prompt
once. The access result, wrong on four of five before and none after, is
what the change was for, and it is consistent with the change. One run
cannot rule out chance. The one over-rated request, eval-46, gained a
`personal` category.

**On the first set, with the new prompt.** This is a regression check, not
a measurement, since the change was prompted by this set. Every one of the
42 requests now gets the same tier as its labels: none lower, none higher.
The fields compare with the first run as vendor name 39 (39), website 40
(41), data categories 32 (29), access 42 (40) and hosting 42 (42).

What is left are misses of form, such as a kept legal suffix or `www.`,
and extra data categories. Neither lowers a tier.

## The rules change, measured on a third batch

After the second batch, the rules had under-rated 7 of 62 labelled
requests, each CRITICAL read as HIGH.

**I measured changing the policy instead, first, and rejected it.** I
tried scoring unknown data like health data (50 points instead of 30) on
the 62, with the rules' answers unchanged. It fixed 3 of the 7, but rated 35
requests higher than their labels instead of 25, and the tiers that
matched their labels fell from 30 to 23. Nearly every vague request would
become CRITICAL, which empties the tier of meaning. The causes were in the
rules, so I changed the rules:

- **Plurals.** Keywords match their plurals. "Patients" was missed
  because only "patient" was listed.
- **Wider lists where a miss lowers the score.** Health data gained study
  participants and what is taken from them (blood, serum, tissue, scans,
  genotypes). Personal data gained the details that identify people
  (names, addresses, dates of birth, salaries). Admin access gained
  "privileged", "domain admin" and "administrator". Write access gained
  edit, update, create and delete. A word found on weak evidence in
  those lists can only raise a score.
- **One false low.** "Internal network" was read as internal data, 10
  points where unknown scores 30. "Internal" describing a network, system,
  server or environment no longer counts as data.

**The third batch.** I chose the words by reading the first two batches,
so those can no longer measure them. I had a third batch of 20
(`evaluation/emails-3.json`) written and labelled the same way:

- **Focus.** Most of it involves health data or write and admin access,
  where an under-rating matters most.
- **Labelling.** It was labelled twice. One label in one email differed and
  was settled against the guide (`evaluation/agreement-3.json`).
- **Order.** I froze the change before running the batch. I committed the
  batch first, then the old rules' figures on it, then the change.

**A tier can hide a dangerous miss.** On the third batch the old rules
under-rated no request at all, yet read health data as unknown five times.
They also missed the vendor's name in 18 of 20 emails, and an unnamed
vendor adds 10 points, which kept those requests CRITICAL. So the
evaluation now also counts each data, access or hosting answer that the
policy scores below its label, whatever the tier did.

| Rules, of 20 | Before | After |
|---|---|---|
| data categories right | 7 | 10 |
| system access right | 5 | 9 |
| answers scored below their labels | 13 | 7 |
| tier lower than labelled | 0 | 0 |
| tier higher than labelled | 8 | 7 |

Vendor name, website and hosting did not change (2, 14 and 8).

**On the first two batches.** These figures are a regression check, not a
measurement, since the words were chosen from these emails:

- Data right on 29 of 62 (11 before) and access on 37 (27).
- Answers scored below their labels: 8 (41 before).
- Under-rated requests: 2 (7 before).
- Over-rated requests: 30 (25 before), with matching tiers unchanged at
  30.

The two left under-rated are eval-18 ("the subjects' visit records") and
eval-33 ("the employee's name and email", beside "internal" found). Each
would take a rule written for one sentence.

**What is left.** Half the third batch's data categories are still wrong.
Five of its seven answers scored below their labels are data, and two are
access. A keyword list will keep missing wording it has not seen. The
change narrows the gap the fallback leaves when the Claude extractor
cannot answer; it does not close it. A partial answer still scores below
none: "internal" found with "personal" missed scores 10 where unknown
scores 30.

**The Claude extractor on the third batch.** I ran it once afterwards,
with today's prompt, through Claude Code as before. For the model, unlike
the rules, the batch was fully held out: I changed neither its prompt nor
anything else because of it.

| Field, of 20 | Claude | Rules, after the change |
|---|---|---|
| vendor name | 19 | 2 |
| website | 19 | 14 |
| data categories | 11 | 10 |
| system access | 20 | 9 |
| hosting | 20 | 8 |
| answers scored below their labels | 1 | 7 |
| tier lower than labelled | 1 | 0 |
| tier higher than labelled | 0 | 7 |

It never fell back to the rules. Eight of its nine data misses keep the
most sensitive labelled category, so cannot lower a score; most add
`personal` beside `health`. The ninth, eval-78, is the first time in any run that the model
left out the most sensitive labelled category. It read line recipes and
packaging specifications as internal only, where the guide calls
manufacturing processes confidential. That took the request from HIGH to
MEDIUM. The rules under-rated nothing here only because their other misses
added points, as described above.

## The Claude extractor through the API, on Haiku

On 16 December I ran the API call path for the first time, on all three
batches, with `claude-haiku-5-5` instead of the Opus model the CLI runs
used. This measures the API path end to end: `messages.parse` enforcing
the schema, the server-side model, and the production fallback to the
rules. No call fell back; no call failed.

```bash
$env:ANTHROPIC_API_KEY = "..."    # billed per call
$env:PYTHONPATH = "src"
.venv\Scripts\python scripts\evaluate_claude_api.py --run
```

### Batch 1 (42 emails)

| Field | Right, of 42 | Share | Opus CLI | Rules |
|---|---|---|---|---|
| vendor name | 35 | 83% | 93% | 26% |
| website | 37 | 88% | 98% | 81% |
| data categories | 36 | 86% | 69% | 17% |
| system access | 41 | 98% | 95% | 43% |
| hosting | 39 | 93% | 100% | 60% |

Tier: 38 the same, 3 under-rated (eval-05, eval-18, eval-33, each
CRITICAL read as HIGH), 1 over-rated (eval-21, MEDIUM read as HIGH).
No answer scored below its label on data, access or hosting.

### Batch 2 (20 emails)

| Field | Right, of 20 | Share | Opus CLI | Rules |
|---|---|---|---|---|
| vendor name | 15 | 75% | 80% | 15% |
| website | 15 | 75% | 90% | 85% |
| data categories | 14 | 70% | 55% | 20% |
| system access | 20 | 100% | 100% | 45% |
| hosting | 15 | 75% | 100% | 55% |

Tier: 19 the same, 0 under-rated, 1 over-rated (eval-57, MEDIUM read as
HIGH). No answer scored below its label.

### Batch 3 (20 emails)

| Field | Right, of 20 | Share | Opus CLI | Rules |
|---|---|---|---|---|
| vendor name | 18 | 90% | 95% | 10% |
| website | 17 | 85% | 95% | 70% |
| data categories | 12 | 60% | 55% | 50% |
| system access | 20 | 100% | 100% | 45% |
| hosting | 16 | 80% | 100% | 40% |

Tier: 19 the same, 0 under-rated, 1 over-rated (eval-65, HIGH read as
CRITICAL). No answer scored below its label.

### What it shows

**Haiku reads these requests well, and differently from Opus.** On the
first batch it got data categories right 86% of the time against Opus's
69%, but vendor names right 83% against 93%. Its most common miss is the
same as Opus's: adding `personal` beside `health`, which never lowers a
tier. Its name misses are mostly kept legal suffixes ("Inc.", "Ltd"),
shortened names ("Fennimore" for "fennimore rsvp") and multi-vendor
emails where it listed both instead of UNKNOWN.

**Hosting is its weakest new field.** Haiku answered `unknown` where the
label says `vendor_cloud` or `on_premises` on 10 of its 25 hosting
misses across the three batches. That is the safe direction (ADR-0007),
but Opus got hosting right on every email in its CLI runs.

**No answer scored below its label.** The access-guessing pattern that
prompted the prompt change is gone: Haiku answered `unknown` where
access is unstated, on all three batches, without the under-ratings the
old prompt caused.

**Three under-rated requests on batch 1** are the same three the rules
under-rate (eval-05, eval-18, eval-33), each CRITICAL read as HIGH.
The other two batches have none. Opus under-rated 2 on batch 1 (before
the prompt fix) and 1 on batch 3.

**Tokens.** Batch 1: 60,724 in and 12,174 out. Batch 2: 29,425 in and
6,339 out. Batch 3: 29,749 in and 7,121 out. Total: 119,898 in and
25,634 out.

## What this does not show

- **Historical data.** The set is synthetic, written for this purpose from
  one labelling guide. Real requests may be harder or easier.
- **Run-to-run variation.** Each prompt was run once per set per model.
  A model's answers vary between runs; these figures are one draw.
- **Inter-person agreement.** See the note on labelling above.

## Keeping it honest

- **The floors.** `tests/test_evaluation.py` holds the rules' figures on
  each batch as floors. A change that does worse on any field, under-rates
  an email not already listed, or scores more answers below their labels,
  fails. A change that does better tightens them in the same commit.
- **Labels stay put.** Labels are not changed to fit results. A label
  shown to be wrong against the guide is corrected, with the reason
  recorded in `evaluation/agreement.json`.
- **Held out only until used.** Once the rules are changed because of
  something a batch showed, it is no longer held out for them. A change
  like that must say so here, and new emails written the same way are
  needed to measure it. The first two batches are no longer held out for
  the rules; the third still is.
