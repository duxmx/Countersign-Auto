# M12: A held-out evaluation set - Results

Written after the work, before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M12-REQ-01a 40 or more synthetic requests, none from the demo, reserved domains | yes | 42 in `evaluation/emails.json`; `test_the_set_is_big_enough_and_apart_from_the_demo`, `test_every_domain_in_the_set_is_reserved` |
| M12-REQ-01b labelled from a guide committed first | yes | `evaluation/labelling-guide.md` committed before the set; `test_every_label_is_valid_and_its_vendor_is_in_the_email` |
| M12-REQ-01c the variations and counts the guide asks for | yes | `test_the_set_covers_what_the_guide_asks_for`; variation tags on every email |
| M12-REQ-01d written without the extractors' code, committed before any run | yes | the history: set committed before `evaluation.py` existed |
| M12-REQ-02a second blind labelling, agreement recorded | yes, with a limit | `evaluation/agreement.json`: every field of every email agreed. Both labellings came from the same process, so this shows consistency, not agreement between people |
| M12-REQ-02b disagreements settled and recorded | yes, none arose | judgement calls recorded instead |
| M12-REQ-03a accuracy per field, through `extract_email` | yes | `src/countersign/extraction/evaluation.py`; `test_an_invented_vendor_name_is_grounded_before_it_is_scored` |
| M12-REQ-03b tier from labels against tier from extraction | yes | `test_health_data_missed_is_an_under_rated_request`, `test_reading_more_risk_than_labelled_is_over_rated_not_under` |
| M12-REQ-03c offline; Claude extractor accepted, stub-tested | yes | `test_the_claude_extractor_can_be_evaluated_without_a_call` |
| M12-REQ-04a floors | yes | `test_the_rules_do_no_worse_than_recorded`, `test_the_rules_under_rate_no_email_beyond_those_recorded` |
| M12-REQ-04b no invented vendor on any email | yes | `test_every_vendor_name_returned_appears_in_its_email` |
| M12-REQ-04c written up; labels not fitted | yes | `docs/evaluation.md` |
| M12-REQ-04d fixes separate, held-out status stated | yes, nothing fixed | `docs/evaluation.md`, "Keeping it honest" |

## Where the plan changed, and why

- **Partial labels.** The design assumed every sample labels all five
  fields. The demo's do not, so the evaluation counts each field only where
  a label states it and compares tiers only for labels that state all
  five. Found when the script was pointed at the demo set.
- **The report's shape.** Planned as counts and id lists; built as misses
  carrying the label and the answer, and tier changes carrying both tiers,
  because the write-up needed to say what was wrong, not only where.
- **A test's arithmetic.** The first under-rating test assumed health read
  as unknown always drops a tier. It drops 17 points (a missing field adds
  3), so the example was moved near a boundary. The same arithmetic is why
  only 3 of 42 requests were under-rated.

## What was learned

- The rules extractor generalises poorly: vendor names 26%, data
  categories 17%. It was built as a narrow floor, and the set shows how
  narrow.
- "Unknown is risky" does most of the safety work: 17 over-rated against
  3 under-rated. But unknown data scores below health and personal data,
  and a partial answer suppresses the unknown points, so a better
  extractor alone cannot make under-rating impossible.
- It never returned a wrong vendor name, but four times it returned
  another company's website, which a reviewer could act on.

## Known gaps carried forward

- The data is synthetic, not historical (JD-R1 stays partial).
- The Claude extractor has not been run on the set (no paid calls).
- Scoring unknown data like the most sensitive category is proposed, not
  made; it would change ADR-0007 and the policy version.
- The rules' clear misses (email-address domains, uploads to a vendor's
  own site read as access, "nothing" as a negation) are not fixed. Fixing
  them from this set would end its held-out status for the rules.
