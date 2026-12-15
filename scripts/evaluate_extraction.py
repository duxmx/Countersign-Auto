"""Print how the rules extractor does on a labelled set (M12).

    python scripts/evaluate_extraction.py                    # the held-out set
    python scripts/evaluate_extraction.py --set src/countersign/demo/sample_emails.json

Runs offline with no credentials. Only the rules extractor is run here;
the Claude extractor's runs are replayed by ``evaluate_claude_cli.py``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TextIO

from countersign.extraction.evaluation import FIELDS, EvaluationReport, evaluate, load_set
from countersign.extraction.heuristic import HeuristicExtractor

DEFAULT_SET = Path(__file__).resolve().parents[1] / "evaluation" / "emails.json"


def render(report: EvaluationReport, out: TextIO) -> None:
    out.write(f"{report.total} emails\n\n")
    out.write(f"{'field':<16} {'right':>5} {'of':>4}  share\n")
    for field in FIELDS:
        right, of = report.correct(field), report.labelled[field]
        share = f"{right / of:.0%}" if of else "-"
        out.write(f"{field:<16} {right:>5} {of:>4}  {share}\n")
    same = report.tiers_compared - len(report.under_rated) - len(report.over_rated)
    out.write(
        f"\ntier: {len(report.under_rated)} under-rated, {len(report.over_rated)} over-rated,"
        f" {same} the same, of {report.tiers_compared} labelled in full\n"
    )
    for label, changes in (("under", report.under_rated), ("over", report.over_rated)):
        for c in changes:
            out.write(
                f"  {label:<5} {c.sample_id}: labelled {c.labelled}, extracted {c.extracted}\n"
            )
    out.write(
        f"\nscored below the label: {len(report.under_scored)} data, access or hosting answers\n"
    )
    for m in report.under_scored:
        out.write(f"  {m.sample_id} {m.field}: label {m.expected!r}, got {m.got!r}\n")
    if report.misses:
        out.write("\nmisses\n")
        for m in report.misses:
            out.write(f"  {m.sample_id} {m.field}: label {m.expected!r}, got {m.got!r}\n")


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", type=Path, default=DEFAULT_SET, help="a labelled set file")
    args = parser.parse_args(argv)
    render(evaluate(HeuristicExtractor(), load_set(args.set)), out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
