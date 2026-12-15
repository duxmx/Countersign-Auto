"""Measure the Claude extractor on the held-out set through Claude Code.

    python scripts/evaluate_claude_cli.py --run           # ask the model, save its answers
    python scripts/evaluate_claude_cli.py                 # replay them under today's prompt
    python scripts/evaluate_claude_cli.py --as-recorded   # replay under the prompt they were given

The product calls the Anthropic API, which bills per call. This script
runs the product's own ``LlmExtractor`` (its system prompt, its output
schema, its validation) and the production fallback to the rules, but
hands it a client that answers through the Claude Code CLI in print mode
instead of the API. So it measures the prompt and the model, not the API
call path: Claude Code's own request carries no server-side model
fallback, and structured output is enforced by Claude Code rather than by
``messages.parse``.

``--run`` needs the ``claude`` command, signed in. Every answer is saved
with the run's settings, so the figures can be checked again, and are by
``tests/test_evaluation_claude.py``, without calling anything.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TextIO

from countersign.extraction import llm
from countersign.extraction.email import EmailText
from countersign.extraction.evaluation import EvaluationReport, evaluate, load_set
from countersign.extraction.facts import Extraction
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.llm import LlmExtractor
from countersign.extraction.pipeline import FallbackExtractor

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "evaluation" / "emails.json"
DEFAULT_ANSWERS = ROOT / "evaluation" / "runs" / "claude-code-opus-5-5.json"

# A user message the extractor builds, keyed to the answer it got.
Answers = dict[str, dict[str, Any]]
Runner = Callable[[list[str], str], str]


def run_claude(args: list[str], cwd: str) -> str:
    """One ``claude -p`` call; its JSON result on stdout."""
    done = subprocess.run(
        args,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    return done.stdout


class ClaudeCodeClient:
    """Stands in for ``anthropic.Anthropic`` where ``LlmExtractor`` uses it:
    ``client.beta.messages.parse(...)``, answered by the Claude Code CLI.

    In replay mode it answers from saved answers and calls nothing; a
    message it has no answer for is a failed extraction, as an API error
    would be. Saved answers belong to the system prompt they were given:
    asked under any other prompt, the client has no answer, so a changed
    prompt cannot pass on its predecessor's answers.
    """

    def __init__(
        self,
        *,
        answers: Answers,
        live: bool,
        system_prompt: str | None = None,
        runner: Runner = run_claude,
    ) -> None:
        self.answers = answers
        self.system_prompt = system_prompt
        self._live = live
        self._runner = runner
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs: Any) -> SimpleNamespace:
        (message,) = kwargs["messages"]
        user = message["content"]
        if self.system_prompt is None:
            self.system_prompt = kwargs["system"]
        answer: dict[str, Any] = {}
        if kwargs["system"] == self.system_prompt:
            if self._live and user not in self.answers:
                self.answers[user] = self._ask(kwargs, user)
            answer = self.answers.get(user, {})
        structured = answer.get("structured_output")
        return SimpleNamespace(
            parsed_output=None if structured is None else kwargs["output_format"](**structured),
            stop_reason=answer.get("stop_reason", "error"),
            model=answer.get("model", kwargs["model"]),
            stop_details=None,
        )

    def _ask(self, kwargs: dict[str, Any], user: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as scratch:
            system = Path(scratch) / "system.txt"
            system.write_text(kwargs["system"], encoding="utf-8")
            args = [
                "claude",
                "-p",
                user,
                "--system-prompt-file",
                str(system),
                "--json-schema",
                json.dumps(kwargs["output_format"].model_json_schema()),
                "--model",
                kwargs["model"],
                "--effort",
                kwargs["output_config"]["effort"],
                "--tools",
                "",
                "--strict-mcp-config",
                "--setting-sources",
                "",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--max-turns",
                "3",
            ]
            out = self._runner(args, scratch)
        try:
            result = json.loads(out)
        except json.JSONDecodeError:
            return {"stop_reason": "error", "error": "no JSON from claude"}
        stop = "end_turn" if result.get("subtype") == "success" else "error"
        if result.get("stop_reason") == "refusal":
            stop = "refusal"
        models = list(result.get("modelUsage") or {})
        return {
            "structured_output": result.get("structured_output"),
            "stop_reason": stop,
            "model": models[0] if len(models) == 1 else kwargs["model"],
        }


class Watched:
    """The production composition, recording which emails fell back."""

    name = "llm"

    def __init__(self, client: ClaudeCodeClient, model: str) -> None:
        self._inner = FallbackExtractor(LlmExtractor(client, model=model), HeuristicExtractor())
        self.fell_back: list[str] = []

    def extract(self, email: EmailText) -> Extraction:
        record = self._inner.extract(email)
        if record.fallback_reason:
            self.fell_back.append(email.subject)
        return record


def measure(
    samples: list[dict[str, Any]],
    client: ClaudeCodeClient,
    model: str,
    *,
    prompt: str | None = None,
) -> tuple[EvaluationReport, list[str]]:
    """Run the extractor over ``samples``. With ``prompt``, the extractor
    sends that system prompt instead of today's, to replay a run as it was
    recorded."""
    extractor = Watched(client, model)
    original = llm.SYSTEM_PROMPT
    if prompt is not None:
        llm.SYSTEM_PROMPT = prompt
    try:
        report = evaluate(extractor, samples)
    finally:
        llm.SYSTEM_PROMPT = original
    by_subject = {s["email"]["subject"]: s["id"] for s in samples}
    return report, [by_subject[s] for s in extractor.fell_back]


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    sys.path.insert(0, str(ROOT / "scripts"))
    from evaluate_extraction import render

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="ask the model; needs claude")
    parser.add_argument("--set", type=Path, default=DEFAULT_SET)
    parser.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS)
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument(
        "--as-recorded",
        action="store_true",
        help="replay under the system prompt the answers were recorded with",
    )
    args = parser.parse_args(argv)

    saved = json.loads(args.answers.read_text(encoding="utf-8")) if args.answers.exists() else {}
    recorded = saved.get("system_prompt")
    if args.run and recorded is not None and recorded != llm.SYSTEM_PROMPT:
        parser.error("those answers were recorded under another prompt; pass a new --answers file")
    client = ClaudeCodeClient(
        answers=saved.get("answers", {}), live=args.run, system_prompt=recorded
    )
    prompt = recorded if args.as_recorded else None
    report, fell_back = measure(load_set(args.set), client, args.model, prompt=prompt)
    if args.run:
        version = subprocess.run(
            ["claude", "--version"], capture_output=True, text=True, check=False
        ).stdout.strip()
        args.answers.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "about": "Raw answers from the Claude extractor's prompt and schema, run through "
            "the Claude Code CLI rather than the API (scripts/evaluate_claude_cli.py). "
            "Keyed by the user message the extractor sent, under system_prompt.",
            "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "host": version,
            "model": args.model,
            "effort": "low",
            "system_prompt": llm.SYSTEM_PROMPT,
            "answers": client.answers,
        }
        args.answers.write_bytes(
            (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        )
    render(report, out)
    out.write(f"\nfell back to the rules: {len(fell_back)} {sorted(fell_back)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
