import pytest

from countersign.auth import Role
from countersign.auth.principals import (
    AuthenticationError,
    authenticate,
    deactivate_principal,
    issue_key,
    revoke_key,
)


@pytest.mark.parametrize("role", list(Role))
def test_valid_key_resolves_to_its_principal(db, principals, role):
    """Covers: M2-REQ-02a"""
    issued = principals[role.value]
    principal = authenticate(db, issued.raw_key)
    assert principal == issued.principal
    assert principal.role == role


def _wrong_secret(db, principals):
    raw = principals["reviewer"].raw_key
    return raw[:-1] + ("A" if raw[-1] != "A" else "B")


def _revoked(db, principals):
    issued = principals["reviewer"]
    revoke_key(db, issued.key.id, expected_version=issued.key.version, actor="admin-1")
    return issued.raw_key


def _deactivated(db, principals):
    issued = principals["reviewer"]
    p = issued.principal
    deactivate_principal(db, p.id, expected_version=p.version, actor="admin-1")
    return issued.raw_key


CASES = {
    "malformed": lambda db, p: "not-a-key",
    "not a string": lambda db, p: None,
    "unknown prefix": lambda db, p: "cs_00000000_" + "a" * 43,
    "wrong secret": _wrong_secret,
    "revoked": _revoked,
    "deactivated": _deactivated,
}


@pytest.mark.parametrize("case", list(CASES))
def test_every_bad_key_gets_the_same_error(db, principals, case):
    """A caller cannot tell why a key failed, so cannot probe which exist.

    Covers: M2-REQ-02b
    """
    raw = CASES[case](db, principals)
    with pytest.raises(AuthenticationError) as caught:
        authenticate(db, raw)
    assert str(caught.value) == "invalid API key"


def test_other_keys_survive_a_revocation(db, principals):
    """Revoking one key leaves the principal's other keys working.

    Covers: M2-REQ-01b, M2-REQ-06b
    """
    reviewer = principals["reviewer"]
    spare = issue_key(db, reviewer.principal.id, actor="admin-1")
    _revoked(db, principals)
    assert authenticate(db, spare.raw_key).name == reviewer.principal.name


def test_hashes_are_compared_in_constant_time(db, principals, monkeypatch):
    """Covers: M2-REQ-02c"""
    import hmac

    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    authenticate(db, principals["agent"].raw_key)
    assert len(calls) == 1
