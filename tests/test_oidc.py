"""Signing in with Microsoft: settings, the flow and every check on the ID
token, against a fake Microsoft that signs real RS256 tokens (M13)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fakes.oidc import ALICE, CLIENT_ID, CLIENT_SECRET, TENANT_ID, FakeMicrosoft, config
from fakes.wiring import http_service

from countersign.auth.identities import start_attempt
from countersign.auth.oidc import (
    CONSUMERS_TENANT_ID,
    KEYS_TTL,
    Provider,
    SignInFailed,
    TokenRefused,
    code_challenge,
    oidc_config,
)
from countersign.config import Settings
from countersign.connectors.registry import ConfigurationError

REDIRECT = "http://localhost:8000/sign-in/callback"
NONCE = "n" * 43


@pytest.fixture
def microsoft():
    return FakeMicrosoft()


def _provider(microsoft, *, clock=None, sleeps=None):
    http = http_service("microsoft sign-in", microsoft, sleeps=sleeps)
    kwargs = {"clock": clock} if clock else {}
    return Provider(config(microsoft.tenant), http, **kwargs)


@pytest.fixture
def provider(microsoft):
    return _provider(microsoft)


def _validate(provider, token, nonce=NONCE):
    return provider.validate(token, nonce=nonce)


def _refused(provider, token, nonce=NONCE) -> str:
    with pytest.raises(TokenRefused) as refused:
        _validate(provider, token, nonce)
    assert str(refused.value) == "the sign-in could not be verified"
    return refused.value.check


# Settings -----------------------------------------------------------------------

OIDC = (
    "COUNTERSIGN_OIDC_TENANT_ID",
    "COUNTERSIGN_OIDC_CLIENT_ID",
    "COUNTERSIGN_OIDC_CLIENT_SECRET",
)


def _set(monkeypatch, tenant=TENANT_ID, client=CLIENT_ID, secret=CLIENT_SECRET):
    for name, value in zip(OIDC, (tenant, client, secret), strict=True):
        if value is not None:
            monkeypatch.setenv(name, value)


def test_no_settings_means_key_sign_in():
    """Covers: M13-REQ-01b, ADR-0006"""
    assert oidc_config(Settings()) is None


def test_all_three_settings_turn_single_sign_on_on(monkeypatch):
    """Covers: M13-REQ-01a"""
    _set(monkeypatch, tenant=TENANT_ID.upper())
    found = oidc_config(Settings())
    assert found == config()
    assert found.issuer == f"https://login.microsoftonline.com/{TENANT_ID}/v2.0"


@pytest.mark.parametrize("missing", range(3))
def test_some_settings_are_refused_naming_what_is_missing(monkeypatch, missing):
    """Covers: M13-REQ-01c"""
    values = [TENANT_ID, CLIENT_ID, CLIENT_SECRET]
    values[missing] = None
    _set(monkeypatch, *values)
    with pytest.raises(ConfigurationError, match=OIDC[missing]):
        oidc_config(Settings())


@pytest.mark.parametrize("tenant", ["common", "organizations", "contoso.onmicrosoft.com", "x"])
def test_only_one_tenant_is_accepted(monkeypatch, tenant):
    """Covers: M13-REQ-01d"""
    _set(monkeypatch, tenant=tenant)
    with pytest.raises(ConfigurationError, match="one tenant"):
        oidc_config(Settings())


def test_consumers_means_microsofts_personal_account_tenant(monkeypatch):
    """Covers: M13-REQ-01d"""
    _set(monkeypatch, tenant="consumers")
    found = oidc_config(Settings())
    assert found.tenant_id == CONSUMERS_TENANT_ID
    assert found.discovery_url.startswith("https://login.microsoftonline.com/consumers/")


def test_the_client_secret_never_prints(monkeypatch):
    """Covers: M13-REQ-01e"""
    _set(monkeypatch)
    settings = Settings()
    assert CLIENT_SECRET not in repr(settings)
    assert CLIENT_SECRET not in repr(oidc_config(settings))
    assert CLIENT_SECRET in settings.secret_values()


# The flow -----------------------------------------------------------------------


def test_the_sign_in_url_carries_pkce_state_and_nonce(db, provider):
    """Covers: M13-REQ-02a"""
    _, attempt = start_attempt(db)
    url = provider.authorize_url(attempt, REDIRECT)
    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert url.startswith(f"https://login.microsoftonline.com/{TENANT_ID}/oauth2/v2.0/authorize?")
    assert query == {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "response_mode": "query",
        "scope": "openid profile",
        "state": attempt.state,
        "nonce": attempt.nonce,
        "code_challenge": code_challenge(attempt.code_verifier),
        "code_challenge_method": "S256",
    }
    assert attempt.code_verifier not in url
    assert CLIENT_SECRET not in url


def test_the_code_challenge_is_rfc_7636s_example():
    """Covers: M13-REQ-02a"""
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert code_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_a_sign_in_returns_the_account_microsoft_vouched_for(db, microsoft, provider):
    """Covers: M13-REQ-02a, M13-REQ-04a"""
    _, attempt = start_attempt(db)
    code, state = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    assert state == attempt.state
    account = provider.redeem(code, attempt, REDIRECT)
    assert (account.tenant_id, account.object_id) == (TENANT_ID, ALICE)
    assert account.username == "alice@example.test"


def test_a_code_works_once(db, microsoft, provider):
    """Covers: M13-REQ-02c"""
    _, attempt = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    provider.redeem(code, attempt, REDIRECT)
    with pytest.raises(SignInFailed, match="invalid_grant"):
        provider.redeem(code, attempt, REDIRECT)


def test_a_code_needs_the_attempts_own_verifier(db, microsoft, provider):
    """PKCE: a code intercepted on its way back is useless without the
    verifier, which never left the server.

    Covers: M13-REQ-02a
    """
    _, attempt = start_attempt(db)
    _, other = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    with pytest.raises(SignInFailed, match="invalid_grant"):
        provider.redeem(code, other, REDIRECT)


def test_the_wrong_client_secret_is_refused(db, microsoft):
    """Covers: M13-REQ-02d"""
    microsoft.client_secret = "rotated"
    provider = _provider(microsoft)
    _, attempt = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    with pytest.raises(SignInFailed, match="invalid_client"):
        provider.redeem(code, attempt, REDIRECT)


def test_an_answer_without_an_id_token_fails_cleanly(db, microsoft, provider):
    """Covers: M13-REQ-02d"""
    _, attempt = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    microsoft.failures.add(200, method="POST")
    with pytest.raises(SignInFailed, match="id_token"):
        provider.redeem(code, attempt, REDIRECT)


def test_discovery_naming_another_issuer_is_refused(microsoft, provider):
    """Covers: M13-REQ-03b"""
    real = microsoft._discovery

    def other_issuer(request):
        response = real(request)
        body = response.json() | {"issuer": "https://login.microsoftonline.com/x/v2.0"}
        return httpx2.Response(200, json=body)

    microsoft._discovery = other_issuer
    with pytest.raises(SignInFailed, match="COUNTERSIGN_OIDC_TENANT_ID"):
        _validate(provider, microsoft.id_token(microsoft.claims(nonce=NONCE)))


# Microsoft's calls and ADR-0011 -----------------------------------------------------


def test_discovery_and_keys_are_retried_and_cached(microsoft):
    """Covers: M13-REQ-07b, ADR-0011"""
    sleeps: list[float] = []
    provider = _provider(microsoft, sleeps=sleeps)
    microsoft.failures.add(503, method="GET", times=2)
    token = microsoft.id_token(microsoft.claims(nonce=NONCE))
    _validate(provider, token)
    _validate(provider, token)
    assert microsoft.calls == ["openid-configuration"] * 3 + ["keys"]
    assert len(sleeps) == 2


def test_redeeming_a_code_is_not_repeated_after_sending(db, microsoft, provider):
    """A code works once, so a retry after a lost answer could only fail.

    Covers: M13-REQ-07b, ADR-0011
    """
    _, attempt = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    microsoft.failures.add(httpx2.ReadTimeout, method="POST")
    with pytest.raises(SignInFailed, match="no answer after sending"):
        provider.redeem(code, attempt, REDIRECT)
    assert microsoft.calls.count("token") == 1


def test_microsoft_unreachable_fails_cleanly(db, microsoft):
    """Covers: M13-REQ-02d"""
    provider = _provider(microsoft)
    microsoft.failures.add(httpx2.ConnectError, times=10)
    _, attempt = start_attempt(db)
    with pytest.raises(SignInFailed):
        provider.authorize_url(attempt, REDIRECT)


def test_a_rotated_key_is_fetched_once(microsoft, provider):
    """Covers: M13-REQ-03e"""
    _validate(provider, microsoft.id_token(microsoft.claims(nonce=NONCE)))
    microsoft.rotate()
    account = _validate(provider, microsoft.id_token(microsoft.claims(nonce=NONCE)))
    assert account.object_id == ALICE
    assert microsoft.calls.count("keys") == 2


def test_a_key_microsoft_never_published_is_refused_after_one_fetch(microsoft, provider):
    """Covers: M13-REQ-03e"""
    _validate(provider, microsoft.id_token(microsoft.claims(nonce=NONCE)))
    microsoft.rotate(publish=False)
    assert _refused(provider, microsoft.id_token(microsoft.claims(nonce=NONCE))) == (
        "unknown signing key"
    )
    assert microsoft.calls.count("keys") == 2


def test_the_keys_are_fetched_again_after_a_day(microsoft):
    """Covers: M13-REQ-03e"""
    now = [datetime(2026, 12, 15, tzinfo=UTC)]
    provider = _provider(microsoft, clock=lambda: now[0])
    token = microsoft.id_token(microsoft.claims(nonce=NONCE))
    _validate(provider, token)
    now[0] += KEYS_TTL - timedelta(seconds=1)
    _validate(provider, token)
    assert microsoft.calls.count("keys") == 1
    now[0] += timedelta(seconds=1)
    _validate(provider, token)
    assert microsoft.calls.count("keys") == 2


# The ID token, one check at a time --------------------------------------------------


def test_a_valid_token_passes(microsoft, provider):
    """The baseline every refusal below differs from in one way.

    Covers: M13-REQ-03
    """
    account = _validate(provider, microsoft.id_token(microsoft.claims(nonce=NONCE)))
    assert account.object_id == ALICE


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"aud": "someone-elses-app"}, "audience"),
        ({"iss": "https://login.microsoftonline.com/x/v2.0"}, "issuer"),
        ({"iss": "https://sts.windows.net/" + TENANT_ID + "/"}, "issuer"),
        # Times are seconds from when the test runs, not when it was collected.
        ({"exp": -61}, "expired"),
        ({"nbf": 120}, "not yet valid"),
        ({"iat": 120}, "not yet valid"),
        ({"nonce": "m" * 43}, "nonce"),
        ({"tid": "99999999-2222-3333-4444-555555555555"}, "tenant"),
        ({"oid": "alice@example.test"}, "object id"),
        ({"oid": None}, "missing claim"),
        ({"tid": None}, "missing claim"),
        ({"nonce": None}, "missing claim"),
        ({"exp": None}, "missing claim"),
        ({"nbf": None}, "missing claim"),
        ({"iat": None}, "missing claim"),
    ],
    ids=lambda v: v if isinstance(v, str) else next(iter(v)),
)
def test_a_token_failing_one_check_is_refused(microsoft, provider, change, check):
    """Covers: M13-REQ-03b, M13-REQ-03c"""
    now = int(time.time())
    timed = {k: now + v for k, v in change.items() if k in ("exp", "nbf", "iat") and v}
    claims = microsoft.claims(nonce=NONCE) | change | timed
    claims = {k: v for k, v in claims.items() if v is not None}
    assert _refused(provider, microsoft.id_token(claims)) == check


def test_a_minute_of_clock_difference_is_tolerated(microsoft, provider):
    """Covers: M13-REQ-03b"""
    now = int(time.time())
    claims = microsoft.claims(nonce=NONCE, exp=now - 30, nbf=now + 30, iat=now + 30)
    assert _validate(provider, microsoft.id_token(claims)).object_id == ALICE


def test_a_token_signed_by_another_key_is_refused(microsoft, provider):
    """Same key id, someone else's key.

    Covers: M13-REQ-03a
    """
    forger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = microsoft.id_token(microsoft.claims(nonce=NONCE), key=forger)
    assert _refused(provider, token) == "signature"


def test_a_token_changed_after_signing_is_refused(microsoft, provider):
    """Covers: M13-REQ-03a"""
    header, _, signature = microsoft.id_token(microsoft.claims(nonce=NONCE)).split(".")
    claims = microsoft.claims(nonce=NONCE, oid="bbbbbbbb-0000-0000-0000-000000000002")
    forged_body = jwt.utils.base64url_encode(json.dumps(claims).encode()).decode()
    assert _refused(provider, f"{header}.{forged_body}.{signature}") == "signature"


def test_an_unsigned_token_is_refused(microsoft, provider):
    """Covers: M13-REQ-03a"""
    token = jwt.encode(microsoft.claims(nonce=NONCE), None, algorithm="none")
    assert _refused(provider, token) == "algorithm"


def test_hs256_keyed_with_the_public_key_is_refused(microsoft, provider):
    """The classic confusion: sign with HMAC, using the published public
    key as the shared secret, and hope the verifier lets the token choose.

    Covers: M13-REQ-03a
    """
    public_pem = (
        microsoft.private_key()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    header = jwt.utils.base64url_encode(
        json.dumps({"alg": "HS256", "typ": "JWT", "kid": microsoft.kid}).encode()
    )
    body = jwt.utils.base64url_encode(json.dumps(microsoft.claims(nonce=NONCE)).encode())
    signature = jwt.utils.base64url_encode(
        hmac.new(public_pem, header + b"." + body, hashlib.sha256).digest()
    )
    token = b".".join((header, body, signature)).decode()
    assert _refused(provider, token) == "algorithm"


@pytest.mark.parametrize("token", ["", "not.a.token", "a.b", "eyJhbGciOiJSUzI1NiJ9.e30"], ids=repr)
def test_a_malformed_token_is_refused(provider, token):
    """Covers: M13-REQ-03d"""
    assert _refused(provider, token) in ("malformed", "algorithm", "no key id")


def test_a_token_without_a_key_id_is_refused(microsoft, provider):
    """Covers: M13-REQ-03a"""
    token = jwt.encode(microsoft.claims(nonce=NONCE), microsoft.private_key(), algorithm="RS256")
    assert _refused(provider, token) == "no key id"


def test_a_missing_user_name_falls_back_to_the_object_id(microsoft, provider):
    """Covers: M13-REQ-05e"""
    claims = microsoft.claims(nonce=NONCE, preferred_username=None)
    assert _validate(provider, microsoft.id_token(claims)).username == ALICE


def test_a_user_name_cannot_carry_control_characters(microsoft, provider):
    """It is shown in the dashboard and written to logs.

    Covers: M13-REQ-05e
    """
    claims = microsoft.claims(nonce=NONCE, preferred_username="alice\r\nadmin-1 linked")
    assert _validate(provider, microsoft.id_token(claims)).username == "aliceadmin-1 linked"


def test_the_role_comes_from_countersign_not_the_token(microsoft, provider):
    """Whatever the token claims, what comes back is an account and nothing
    that could grant anything.

    Covers: M13-REQ-04c
    """
    claims = microsoft.claims(nonce=NONCE, roles=["reviewer"], groups=["admins"])
    account = _validate(provider, microsoft.id_token(claims))
    assert set(vars(account)) == {"tenant_id", "object_id", "username"}


def test_personal_accounts_sign_in_through_their_fixed_tenant(db):
    """Covers: M13-REQ-01d"""
    microsoft = FakeMicrosoft(tenant="consumers")
    provider = _provider(microsoft)
    _, attempt = start_attempt(db)
    code, _ = microsoft.sign_in(provider.authorize_url(attempt, REDIRECT))
    account = provider.redeem(code, attempt, REDIRECT)
    assert account.tenant_id == CONSUMERS_TENANT_ID
