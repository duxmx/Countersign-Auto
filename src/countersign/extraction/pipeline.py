"""Choosing an extractor, falling back, and the grounding check on the way out.

``extract_email`` is the only way extraction results leave this package:
it applies ADR-0008's vendor-name check to whatever extractor ran, so a new
extractor cannot forget it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from countersign.config import Settings
from countersign.extraction.email import EmailText
from countersign.extraction.facts import Extraction
from countersign.extraction.grounding import enforce_vendor_grounding
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.llm import LlmExtractor

log = logging.getLogger(__name__)


class Extractor(Protocol):
    name: str

    def extract(self, email: EmailText) -> Extraction: ...


class FallbackExtractor:
    """Try the primary; on an API error or an unusable answer, use the fallback.

    Catches exactly ``anthropic.AnthropicError`` and ``ValueError`` (which
    includes pydantic's ValidationError and ExtractionFailed). Anything else
    is a bug in our code and must surface, not hide behind a quieter result.
    """

    def __init__(self, primary: Extractor, fallback: Extractor) -> None:
        self._primary = primary
        self._fallback = fallback
        self.name = primary.name

    def extract(self, email: EmailText) -> Extraction:
        # Imported on use, as in build_extractor: this class exists only when
        # a key is set.
        import anthropic

        try:
            return self._primary.extract(email)
        except (anthropic.AnthropicError, ValueError) as exc:
            record = self._fallback.extract(email)
            reason = f"{type(exc).__name__}: {exc}"[:500]
            log.warning(
                "extractor fell back",
                extra={
                    "primary": self._primary.name,
                    "fallback": self._fallback.name,
                    "reason": reason,
                },
            )
            return record.model_copy(update={"fallback_reason": reason})


def build_extractor(
    settings: Settings,
    *,
    client_factory: Callable[[str], Any] | None = None,
) -> Extractor:
    """Rules alone without a key; Claude with rules behind it when one is set.

    No key means no client is built at all. With a key, it is passed to the
    client explicitly, so the SDK never falls back to credentials it found
    elsewhere, such as a CLI login on disk (M3-REQ-06b).
    """
    if not settings.anthropic_api_key:
        return HeuristicExtractor()
    # The SDK takes seconds to import, so only a run that will use it pays
    # for it: every command starts faster with no key set.
    import anthropic

    factory = client_factory or (lambda key: anthropic.Anthropic(api_key=key))
    llm = LlmExtractor(factory(settings.anthropic_api_key), model=settings.llm_model)
    return FallbackExtractor(llm, HeuristicExtractor())


def extract_email(extractor: Extractor, email: EmailText) -> Extraction:
    """Run ``extractor`` and enforce ADR-0008 on its answer."""
    record = extractor.extract(email)
    facts, rejected = enforce_vendor_grounding(record.facts, email.text)
    return record.model_copy(update={"facts": facts, "rejected_vendor_name": rejected})
