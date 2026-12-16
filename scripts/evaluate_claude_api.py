"""Measure the Claude extractor on the labelled sets through the Anthropic API.

    python scripts/evaluate_claude_api.py --run    # call the API, save its answers
    python scripts/evaluate_claude_api.py          # replay the saved answers

``--run`` is the one script here that costs money: it makes one API call
per labelled email (82 across the three sets) on the model given, by
default the cheapest current one. It needs a credential the Anthropic SDK
finds by itself: ``ANTHROPIC_API_KEY`` in the environment, or a sign-in
made with ``ant auth login``. The script never reads, prints or saves it.

Unlike ``evaluate_claude_cli.py``, this runs the product's real call path:
``anthropic.Anthropic().beta.messages.parse`` with the product's request,
so the API enforces the schema and the SDK parses the answer. The
production fallback to the rules is in place, as it is in the product.

Every answer is saved with the run's settings and token counts, so the
figures can be checked again without calling anything. An email whose
call failed is asked again on the next ``--run``; the rest are not.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from countersign.extraction import llm
from countersign.extraction.evaluation import load_set

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_claude_cli import ClaudeCodeClient, measure  # noqa: E402

DEFAULT_MODEL = "claude-haiku-5-5"
EVALUATION = ROOT / "evaluation"
SETS = ("emails", "emails-2", "emails-3")


def answers_path(set_name: str, runs: Path) -> Path:
    return runs / f"{set_name}-api-haiku.json"


class ApiClient(ClaudeCodeClient):
    """The replaying client of the CLI script, asking the real API when live.

    ``api`` is an ``anthropic.Anthropic``; tests pass a fake. A call the
    API or the SDK fails is saved as an error, which the extractor treats
    as an API error would be treated in production: it falls back.
    """

    def __init__(self, *, api: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._api = api

    def _ask(self, kwargs: dict[str, Any], user: str) -> dict[str, Any]:
        import anthropic

        try:
            response = self._api.beta.messages.parse(**kwargs)
        except (anthropic.AnthropicError, ValueError) as exc:
            # The class name only: an error message can quote the request.
            return {"stop_reason": "error", "error": type(exc).__name__}
        parsed = response.parsed_output
        usage = response.usage
        return {
            "structured_output": None if parsed is None else parsed.model_dump(mode="json"),
            "stop_reason": response.stop_reason,
            "model": response.model,
            "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
        }


def failed(answer: dict[str, Any]) -> bool:
    return answer.get("stop_reason") == "error"


def main(argv: list[str] | None = None, out: TextIO = sys.stdout, api: Any = None) -> int:
    from evaluate_extraction import render

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="call the API; this is billed")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--evaluation", type=Path, default=EVALUATION, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    runs = args.evaluation / "runs"

    if args.run and api is None:
        import anthropic

        try:
            api = anthropic.Anthropic()
        except anthropic.AnthropicError:
            parser.error("no credential found: set ANTHROPIC_API_KEY or run `ant auth login`")

    status = 0
    for name in SETS:
        path = answers_path(name, runs)
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        recorded = saved.get("system_prompt")
        if args.run and recorded is not None and recorded != llm.SYSTEM_PROMPT:
            parser.error(f"{path.name} was recorded under another prompt; move it aside first")
        answers = saved.get("answers", {})
        if args.run:
            answers = {user: a for user, a in answers.items() if not failed(a)}
        client = ApiClient(api=api, answers=answers, live=args.run, system_prompt=recorded)
        model = args.model if args.run else saved.get("model", args.model)
        report, fell_back = measure(load_set(args.evaluation / f"{name}.json"), client, model)

        errors = sum(1 for a in client.answers.values() if failed(a))
        if args.run and client.answers and errors == len(client.answers):
            out.write(f"{name}: every call failed, nothing saved. Check the credential.\n")
            return 1
        if args.run:
            runs.mkdir(parents=True, exist_ok=True)
            record = {
                "about": "Raw answers from the Claude extractor, run through the Anthropic "
                "API with the product's own request (scripts/evaluate_claude_api.py). "
                "Keyed by the user message the extractor sent, under system_prompt.",
                "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "host": "Anthropic API, messages.parse",
                "model": args.model,
                "effort": "low",
                "system_prompt": llm.SYSTEM_PROMPT,
                "answers": client.answers,
            }
            path.write_bytes((json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode())
            status = max(status, 1 if errors else 0)

        used = [a["usage"] for a in client.answers.values() if "usage" in a]
        out.write(f"\n== {name} ({model}) ==\n")
        render(report, out)
        out.write(f"\nfell back to the rules: {len(fell_back)} {sorted(fell_back)}\n")
        out.write(
            f"calls answered: {len(used)}, failed: {errors}, "
            f"tokens in: {sum(u['input_tokens'] for u in used)}, "
            f"out: {sum(u['output_tokens'] for u in used)}\n"
        )
    return status


if __name__ == "__main__":
    sys.exit(main())
