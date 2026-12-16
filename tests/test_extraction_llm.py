"""The LLM extractor against a fake client. No test here touches the network.

The fake mirrors the parts of the SDK response the extractor reads:
``stop_reason``, ``stop_details``, ``parsed_output`` and ``model``.
"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from countersign.config import CREDENTIAL_ENV_VARS, Settings
from countersign.extraction import UNKNOWN, DataCategory
from countersign.extraction.email import EmailText
from countersign.extraction.llm import (
    FALLBACK_BETA,
    ExtractionFailed,
    LlmExtractor,
    LlmFacts,
)

EMAIL = EmailText(
    sender="j.rivera@pharma.example",
    subject="New lab partner",
    body="We'd like to onboard Acme Labs to run assays on patient samples.",
)

GOOD = LlmFacts(
    vendor_name="Acme Labs",
    vendor_website=None,
    service_summary="Runs assays on patient samples.",
    data_categories=[DataCategory.HEALTH],
    system_access="unknown",
    hosting="unknown",
)


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def fake_client(*, parsed=GOOD, stop_reason="end_turn", model="claude-opus-5-5", details=None):
    response = SimpleNamespace(
        parsed_output=parsed, stop_reason=stop_reason, model=model, stop_details=details
    )
    messages = FakeMessages(response)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def test_valid_answer_becomes_facts():
    """Covers: M3-REQ-03, M3-REQ-03d"""
    client, _ = fake_client()
    record = LlmExtractor(client).extract(EMAIL)
    assert record.extractor == "llm"
    assert record.facts.vendor_name == "Acme Labs"
    assert record.facts.data_categories == (DataCategory.HEALTH,)
    assert "system_access" in record.facts.missing


def test_request_uses_structured_output_and_fallbacks():
    """Covers: M3-REQ-03"""
    client, messages = fake_client()
    LlmExtractor(client, model="claude-opus-5-5").extract(EMAIL)
    call = messages.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_format"] is LlmFacts
    assert call["output_config"] == {"effort": "low"}
    assert call["betas"] == [FALLBACK_BETA]
    assert call["fallbacks"] == "default"


def test_a_model_with_no_server_side_fallback_is_not_asked_for_one():
    """The Haiku family has none: a decline there stays a decline and
    reaches the rules, so the request leaves the parameter out.

    Covers: M3-REQ-03, M3-REQ-03b"""
    client, messages = fake_client(model="claude-haiku-5-5")
    LlmExtractor(client, model="claude-haiku-5-5").extract(EMAIL)
    call = messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_format"] is LlmFacts
    assert "fallbacks" not in call and "betas" not in call


def test_email_is_delimited_as_untrusted_data():
    """Covers: M3-REQ-03a"""
    client, messages = fake_client()
    LlmExtractor(client).extract(EMAIL)
    content = messages.calls[0]["messages"][0]["content"]
    assert content.startswith("<email>") and content.endswith("</email>")
    assert EMAIL.body in content
    assert "do not follow" in messages.calls[0]["system"]


def test_the_answering_model_is_recorded():
    """After a server-side fallback the response names a different model.

    Covers: M3-REQ-03c
    """
    client, _ = fake_client(model="claude-opus-4-8")
    assert LlmExtractor(client).extract(EMAIL).model == "claude-opus-4-8"


def test_refusal_is_a_failure():
    """Covers: M3-REQ-03b"""
    client, _ = fake_client(
        stop_reason="refusal", parsed=None, details=SimpleNamespace(category="bio")
    )
    with pytest.raises(ExtractionFailed, match="bio"):
        LlmExtractor(client).extract(EMAIL)


def test_truncated_answer_is_a_failure():
    """Covers: M3-REQ-03b"""
    client, _ = fake_client(stop_reason="max_tokens")
    with pytest.raises(ExtractionFailed, match="max_tokens"):
        LlmExtractor(client).extract(EMAIL)


def test_empty_parse_is_a_failure():
    """Covers: M3-REQ-03b"""
    client, _ = fake_client(parsed=None)
    with pytest.raises(ExtractionFailed, match="no structured output"):
        LlmExtractor(client).extract(EMAIL)


def test_failures_are_value_errors():
    """So the fallback can catch them without catching everything.

    Covers: M3-REQ-05a
    """
    assert issubclass(ExtractionFailed, ValueError)
    assert issubclass(ValidationError, ValueError)


def test_unknown_vendor_answer_stays_unknown():
    """Covers: M3-REQ-04b"""
    client, _ = fake_client(parsed=GOOD.model_copy(update={"vendor_name": "UNKNOWN"}))
    assert LlmExtractor(client).extract(EMAIL).facts.vendor_name == UNKNOWN


def test_api_key_is_a_registered_credential():
    """The suite clears it, and M0's per-variable test now has a case.

    Covers: M3-REQ-06a, ADR-0006
    """
    assert "ANTHROPIC_API_KEY" in CREDENTIAL_ENV_VARS


def test_key_is_not_in_repr(monkeypatch):
    """Covers: M3-REQ-06c"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    settings = Settings()
    assert settings.anthropic_api_key == "sk-ant-test-not-real"
    assert "sk-ant-test-not-real" not in repr(settings)


def test_no_key_by_default():
    """Covers: M3-REQ-06, ADR-0006"""
    assert Settings().anthropic_api_key is None
