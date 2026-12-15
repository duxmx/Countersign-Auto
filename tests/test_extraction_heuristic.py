import pytest

from countersign.demo import load_samples
from countersign.extraction import UNKNOWN, DataCategory, SystemAccess
from countersign.extraction.email import EmailText
from countersign.extraction.heuristic import HeuristicExtractor

SAMPLES = load_samples()


def _email(sample):
    e = sample["email"]
    return EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])


def test_sample_set_is_big_enough_and_varied():
    """Covers: M3-REQ-07a"""
    assert len(SAMPLES) >= 10
    labels = [s["expected"] for s in SAMPLES]
    categories = {c for label in labels for c in label.get("data_categories", [])}
    access = {label.get("system_access") for label in labels} - {None}
    assert categories >= {c.value for c in DataCategory}
    assert access >= {a.value for a in SystemAccess}
    assert any(label.get("vendor_name") == UNKNOWN for label in labels)


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["id"] for s in SAMPLES])
def test_heuristic_matches_every_label(sample):
    """Covers: M3-REQ-07b, M3-REQ-02, JD-R1"""
    facts = HeuristicExtractor().extract(_email(sample)).facts
    got = facts.model_dump(mode="json")
    for field, expected in sample["expected"].items():
        actual = got[field]
        if field == "data_categories":
            actual, expected = sorted(actual), sorted(expected)
        assert actual == expected, field


def test_negation_stays_in_its_sentence():
    """Covers: M3-REQ-02b"""
    email = EmailText(
        sender="a@pharma.example",
        subject="s",
        body="We will not share patient data. Personal data will be shared.",
    )
    facts = HeuristicExtractor().extract(email).facts
    assert facts.data_categories == (DataCategory.PERSONAL,)


def test_negation_after_the_keyword_does_not_cancel_it():
    """Only a negation before the keyword counts: 'patient data, not PII'.

    Covers: M3-REQ-02b
    """
    email = EmailText(
        sender="a@pharma.example", subject="s", body="They receive patient data, not PII."
    )
    facts = HeuristicExtractor().extract(email).facts
    assert facts.data_categories == (DataCategory.HEALTH,)


def test_same_input_same_output():
    """Covers: M3-REQ-02a"""
    email = _email(SAMPLES[0])
    runs = {HeuristicExtractor().extract(email).model_dump_json() for _ in range(5)}
    assert len(runs) == 1


def test_named_vendor_gets_a_summary():
    """Covers: M3-REQ-01a"""
    facts = HeuristicExtractor().extract(_email(SAMPLES[0])).facts
    assert facts.service_summary is not None
    assert "Acme Labs" in facts.service_summary


def test_conflicting_hosting_is_unknown():
    """Covers: M3-REQ-01b, ADR-0007"""
    email = EmailText(
        sender="a@pharma.example",
        subject="s",
        body="It is a SaaS product. It also runs on-premises on our servers.",
    )
    assert HeuristicExtractor().extract(email).facts.hosting.value == "unknown"


def _facts(body):
    email = EmailText(sender="a@pharma.example", subject="s", body=body)
    return HeuristicExtractor().extract(email).facts


def test_a_plural_matches_its_keyword():
    """'Patients' was missed because only 'patient' was listed: health data
    read as unknown, a request scored below its label.

    Covers: M3-REQ-02, ADR-0007"""
    facts = _facts("They take reports from patients and doctors.")
    assert DataCategory.HEALTH in facts.data_categories


def test_a_negated_plural_is_still_excluded():
    """Covers: M3-REQ-02b"""
    facts = _facts("They will not see patients' records. Personal data is shared.")
    assert facts.data_categories == (DataCategory.PERSONAL,)


@pytest.mark.parametrize(
    "body",
    [
        "They store serum from the participants in our oncology trials.",
        "We ship them blood from the volunteers in the study.",
        "Their radiologists read the MRI scans of everyone enrolled in the study.",
        "They hold the results for subjects in our clinical studies.",
    ],
)
def test_study_participants_and_their_samples_are_health_data(body):
    """Covers: M3-REQ-02, ADR-0007"""
    assert DataCategory.HEALTH in _facts(body).data_categories


@pytest.mark.parametrize(
    "body",
    [
        "We send an export of the employee roster.",
        "It holds salaries and bank account details.",
        "Candidates give their name, date of birth and address.",
    ],
)
def test_details_that_identify_people_are_personal_data(body):
    """Covers: M3-REQ-02, ADR-0007"""
    assert DataCategory.PERSONAL in _facts(body).data_categories


@pytest.mark.parametrize(
    "body",
    [
        "Their engineers keep privileged accounts on the LIMS servers.",
        "They get a domain admin test account for phase 3.",
        "Make their consultant an administrator on our SSO tenant.",
    ],
)
def test_elevated_access_in_other_words_is_admin(body):
    """Covers: M3-REQ-02, ADR-0007"""
    assert _facts(body).system_access is SystemAccess.ADMIN


def test_the_internal_network_is_not_internal_data():
    """'Internal network' was read as internal data, scoring 10 points where
    unknown scores 30: a penetration test came out a tier low.

    Covers: M3-REQ-02, ADR-0007"""
    facts = _facts("Scope: the internal network from a test laptop.")
    assert facts.data_categories == (DataCategory.UNKNOWN,)


def test_internal_documents_are_still_internal_data():
    """Covers: M3-REQ-02"""
    facts = _facts("We upload our internal SOP training modules.")
    assert facts.data_categories == (DataCategory.INTERNAL,)
