from types import SimpleNamespace

import anthropic
import pytest

from countersign.config import Settings
from countersign.extraction import UNKNOWN, VendorFacts
from countersign.extraction.email import EmailText
from countersign.extraction.facts import Extraction
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.llm import ExtractionFailed, LlmFacts
from countersign.extraction.pipeline import (
    FallbackExtractor,
    build_extractor,
    extract_email,
)

EMAIL = EmailText(
    sender="j.rivera@pharma.example",
    subject="Assays",
    body="We'd like to onboard Acme Labs to run assays on patient samples.",
)


class Raising:
    name = "llm"

    def __init__(self, exc):
        self.exc = exc

    def extract(self, email):
        raise self.exc


class Returning:
    name = "llm"

    def __init__(self, facts):
        self.facts = facts

    def extract(self, email):
        return Extraction(facts=self.facts, extractor="llm", model="claude-opus-5-5")


def _validation_error():
    try:
        LlmFacts.model_validate({"vendor_name": 3})
    except ValueError as exc:
        return exc
    raise AssertionError("expected a validation error")


@pytest.mark.parametrize(
    "exc",
    [
        anthropic.AnthropicError("service unavailable"),
        ExtractionFailed("model declined (category: None)"),
        _validation_error(),
    ],
    ids=["api-error", "refusal", "invalid-output"],
)
def test_llm_failure_falls_back_with_a_reason(exc):
    """Covers: M3-REQ-05a"""
    record = FallbackExtractor(Raising(exc), HeuristicExtractor()).extract(EMAIL)
    assert record.extractor == "heuristic"
    assert record.fallback_reason.startswith(type(exc).__name__)
    assert record.facts.vendor_name == "Acme Labs"


def test_a_fallback_is_logged_with_its_reason(caplog):
    """Covers: M5-REQ-05e"""
    with caplog.at_level("WARNING", logger="countersign.extraction"):
        FallbackExtractor(Raising(ValueError("unusable")), HeuristicExtractor()).extract(EMAIL)
    (record,) = caplog.records
    assert record.getMessage() == "extractor fell back"
    assert record.reason == "ValueError: unusable"
    assert record.fallback == "heuristic"


@pytest.mark.parametrize("exc", [TypeError("bug"), KeyError("bug"), AttributeError("bug")])
def test_our_own_bug_is_not_hidden(exc):
    """A bug in our code must surface, not be papered over by the fallback.

    Covers: M3-REQ-05b
    """
    with pytest.raises(type(exc)):
        FallbackExtractor(Raising(exc), HeuristicExtractor()).extract(EMAIL)


def test_no_key_means_no_client(monkeypatch):
    """Covers: M3-REQ-06b, ADR-0006"""

    def explode(*args, **kwargs):
        raise AssertionError("a client must not be built without a key")

    monkeypatch.setattr(anthropic, "Anthropic", explode)
    assert isinstance(build_extractor(Settings()), HeuristicExtractor)


def test_key_is_passed_to_the_client_explicitly(monkeypatch):
    """Covers: M3-REQ-06b"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    seen = []
    extractor = build_extractor(
        Settings(), client_factory=lambda key: seen.append(key) or SimpleNamespace()
    )
    assert seen == ["sk-ant-test-not-real"]
    assert isinstance(extractor, FallbackExtractor)


def test_default_client_gets_the_key_without_network(monkeypatch):
    """Building the real SDK client makes no request, and uses our key.

    Covers: M3-REQ-06b
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    extractor = build_extractor(Settings())
    assert extractor._primary._client.api_key == "sk-ant-test-not-real"


def test_invented_vendor_is_caught_in_the_pipeline():
    """Whatever extractor ran, ADR-0008 is enforced on its answer.

    Covers: M3-REQ-04a, ADR-0008
    """
    record = extract_email(Returning(VendorFacts(vendor_name="Trusted Corp")), EMAIL)
    assert record.facts.vendor_name == UNKNOWN
    assert record.rejected_vendor_name == "Trusted Corp"
    assert record.model == "claude-opus-5-5"


def test_vague_email_refuses_to_guess_a_vendor():
    """Covers: M3-REQ-04b, ADR-0008"""
    vague = EmailText(sender="m@pharma.example", subject="Tool", body="Need a new tool, soon.")
    record = extract_email(HeuristicExtractor(), vague)
    assert record.facts.vendor_name == UNKNOWN
    assert "vendor_name" in record.facts.missing
    assert record.rejected_vendor_name is None
