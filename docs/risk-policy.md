# Risk policy

How Countersign turns the facts of a vendor request into a risk tier, and
which questions it then asks. The rules live in
`src/countersign/risk/policy.py` and `src/countersign/risk/questionnaire.py`.
This document states them in plain language, and
`test_policy_document_matches_the_code` fails if the two disagree.

Policy version: `2026-12-11.1`

## Principles

- **Rules, not a model** (ADR-0005). A language model may extract the facts;
  it never decides the tier. Every tier comes with the list of signals and
  points that produced it.
- **Unknown is risky** (ADR-0007). A request that does not say what data the
  vendor gets is scored as if the data were sensitive, and every field left
  out adds points. Vague requests get longer questionnaires; the requester
  can shorten them by saying more.
- **These weights are judgement, not calibration.** They were chosen to give
  a sensible spread across the sample requests, not fitted to real
  incidents. A security team adopting this would set its own.

## Score

The score is the sum of the signals below. Only the most sensitive data
category counts, so naming extra harmless categories neither lowers nor
inflates a score.

### Data

| Value | Points |
|---|---|
| public | 0 |
| internal | 10 |
| confidential | 30 |
| unknown | 30 |
| personal | 35 |
| health | 50 |

### System access

| Value | Points |
|---|---|
| none | 0 |
| read | 10 |
| unknown | 20 |
| write | 20 |
| admin | 35 |

### Hosting

| Value | Points |
|---|---|
| on_premises | 5 |
| vendor_cloud | 10 |
| unknown | 10 |

### Other signals

| Signal | Points |
|---|---|
| vendor not identified | 10 |
| each missing field | 3 |

## Tiers

| Tier | Lowest score |
|---|---|
| MEDIUM | 25 |
| HIGH | 50 |
| CRITICAL | 80 |

Anything below 25 is LOW.

## Floors

Some combinations matter more than their sum. After scoring, these rules
raise the tier if it is lower, and the assessment names any rule that did.

| Rule | Tier |
|---|---|
| admin_access | HIGH |
| health_data_with_write_access | CRITICAL |

- `admin_access`: admin access to company systems is at least HIGH.
- `health_data_with_write_access`: health data with write or admin access is
  CRITICAL. With today's weights, health data with admin access reaches
  CRITICAL on score alone; the rule keeps it there if a weight is lowered.

## Questionnaires

A question is asked for one of three reasons, and each question records
which:

1. **Tier.** Three core questions go to every vendor. MEDIUM adds assurance
   questions (certification, encryption, subprocessors), HIGH adds more
   (penetration testing, access control, retention, continuity), CRITICAL
   adds the rest (audit rights, background checks, data location). Each tier
   asks strictly more than the one below.
2. **Facts.** Health data, personal data, write or admin access, and the
   hosting model each add targeted questions, whatever the tier.
3. **Gaps.** Each field the request left out adds one clarifying question,
   addressed to the requester rather than the vendor.

## Changing the policy

Change the code and this document in the same pull request, and bump the
policy version. Every stored assessment records the version that produced
it, so an old tier keeps its original meaning.
