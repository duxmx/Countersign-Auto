# M12: A held-out evaluation set - Design

- **Status:** Planned

## Files

| Path | Holds |
|---|---|
| `evaluation/labelling-guide.md` | what each label means and the variations the set must cover |
| `evaluation/emails.json` | the emails and their settled labels, with an `about` note |
| `evaluation/agreement.json` | the second labeller's labels and each settled disagreement with its reason |
| `src/countersign/extraction/evaluation.py` | `evaluate(extractor, samples) -> EvaluationReport` |
| `scripts/evaluate_extraction.py` | prints the report for the rules extractor |
| `tests/test_evaluation.py` | the evaluation's own tests, the floors and the grounding check |
| `docs/evaluation.md` | the results and what they mean |

The set lives outside `src/` and `tests/`: it is data about the extractor,
not part of the package, and it is not a test fixture to be edited when a
test fails.

## Writing the set

1. The guide is committed first.
2. A subagent with the guide and `facts.py` (the schema), told not to read
   `extraction/heuristic.py`, `extraction/llm.py` or the demo labels'
   tests, writes the emails and labels.
3. A second subagent with the guide and the emails only labels them blind.
4. Disagreements are settled against the guide and recorded.
5. The set is committed and pushed before `evaluation.py` exists.

Subagents are used because they can be given the guide without the
extractor; the author of this milestone has read the rules extractor and
cannot unread it.

## The evaluation

```python
@dataclass(frozen=True)
class EvaluationReport:
    total: int
    correct: dict[str, int]          # field -> emails right
    misses: dict[str, list[str]]     # field -> sample ids
    under_rated: list[str]           # extracted tier below labelled tier
    over_rated: list[str]
```

A field is right when it equals the label; data categories compare as
sets. The tier comparison scores both fact sets with `risk.assess`. The
labelled facts leave `service_summary` empty, and so do the extracted ones
for the comparison, so it measures only the labelled fields.

## Alternatives rejected

- **Growing the demo set to 40.** The demo's twelve are counted by many
  tests, and they were written with the extractor. Mixing in held-out
  emails would hide which is which.
- **Tuning the rules until the set passes.** That turns a measurement into
  a second training set. Fixes are separate and the write-up says so.
- **Scoring tiers by hand for all 40.** The policy itself is already
  checked against hand-computed tiers (M4-REQ-08). Here the question is
  what extraction errors do to the tier, which comparing the two fact
  sets answers.
