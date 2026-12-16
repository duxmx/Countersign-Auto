"""A fake Microsoft identity platform: discovery, signing keys, the token
endpoint, and a person signing in.

Built from Microsoft's public documentation of the v2.0 endpoints. It signs
real RS256 tokens with RSA keys it makes per instance, so the code under
test verifies real signatures. It is strict where Microsoft is: a code
works once, only for the redirect URI and client it was issued to, and only
with the PKCE verifier whose challenge was sent at sign-in.

What it cannot show is that Microsoft's real tokens look like this; the
live check does (``docs/sso-live-run.md``).
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from countersign.auth.oidc import AUTHORITY, CONSUMERS_TENANT_ID, OidcConfig
from fakes.failures import FailureQueue

TENANT_ID = "11111111-2222-3333-4444-555555555555"
CLIENT_ID = "cccccccc-0000-0000-0000-00000000c1d0"
CLIENT_SECRET = "fake-client-secret-for-tests"
ALICE = "aaaaaaaa-0000-0000-0000-000000000001"
BOB = "bbbbbbbb-0000-0000-0000-000000000002"


def config(tenant: str = TENANT_ID) -> OidcConfig:
    return OidcConfig(tenant=tenant, client_id=CLIENT_ID, client_secret=CLIENT_SECRET)


@dataclass
class _Grant:
    """What Microsoft remembers about a code between sign-in and redemption."""

    claims: dict[str, Any]
    challenge: str
    redirect_uri: str
    client_id: str
    used: bool = False


@dataclass
class FakeMicrosoft:
    tenant: str = TENANT_ID
    client_id: str = CLIENT_ID
    client_secret: str = CLIENT_SECRET
    failures: FailureQueue = field(default_factory=FailureQueue)
    calls: list[str] = field(default_factory=list)
    # Set to change what the token endpoint answers with.
    token_override: str | None = None

    def __post_init__(self) -> None:
        self._kids = itertools.count(1)
        self._keys: dict[str, rsa.RSAPrivateKey] = {}
        self._published: list[str] = []
        self.kid = self.rotate()
        self._grants: dict[str, _Grant] = {}

    # Keys -----------------------------------------------------------------

    @property
    def tenant_id(self) -> str:
        return CONSUMERS_TENANT_ID if self.tenant == "consumers" else self.tenant

    @property
    def issuer(self) -> str:
        return f"{AUTHORITY}/{self.tenant_id}/v2.0"

    def rotate(self, *, publish: bool = True) -> str:
        """Make a new signing key and sign with it from now on."""
        kid = f"key-{next(self._kids)}"
        self._keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        if publish:
            self._published.append(kid)
        self.kid = kid
        return kid

    def private_key(self, kid: str | None = None) -> rsa.RSAPrivateKey:
        return self._keys[kid or self.kid]

    def _jwks(self) -> dict[str, Any]:
        keys = []
        for kid in self._published:
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self._keys[kid].public_key()))
            keys.append({**jwk, "kid": kid, "use": "sig", "kty": "RSA"})
        return {"keys": keys}

    # Tokens ---------------------------------------------------------------

    def claims(self, *, nonce: str, object_id: str = ALICE, **overrides: Any) -> dict[str, Any]:
        now = int(time.time())
        claims: dict[str, Any] = {
            "ver": "2.0",
            "iss": self.issuer,
            "aud": self.client_id,
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
            "nonce": nonce,
            "tid": self.tenant_id,
            "oid": object_id,
            "sub": "pairwise-subject-" + object_id[:8],
            "preferred_username": "alice@example.test",
            "name": "Alice Example",
        }
        claims.update(overrides)
        return {k: v for k, v in claims.items() if v is not None}

    def id_token(
        self,
        claims: dict[str, Any],
        *,
        kid: str | None = None,
        algorithm: str = "RS256",
        key: Any = None,
        headers: dict[str, Any] | None = None,
    ) -> str:
        signing_key = key if key is not None else self.private_key(kid)
        return jwt.encode(
            claims,
            signing_key,
            algorithm=algorithm,
            headers={"kid": kid or self.kid, **(headers or {})},
        )

    # A person signing in ------------------------------------------------------

    def sign_in(
        self, authorize_url: str, *, object_id: str = ALICE, **claim_overrides: Any
    ) -> tuple[str, str]:
        """The person signs in at ``authorize_url``; returns the ``code`` and
        ``state`` Microsoft would send the browser back with."""
        parts = urlsplit(authorize_url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == self._url("oauth2/v2.0/authorize")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(24)
        self._grants[code] = _Grant(
            claims=self.claims(nonce=query["nonce"], object_id=object_id, **claim_overrides),
            challenge=query["code_challenge"],
            redirect_uri=query["redirect_uri"],
            client_id=query["client_id"],
        )
        return code, query["state"]

    # HTTP -----------------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{AUTHORITY}/{self.tenant}/{path}"

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url).split("?")[0]
        routes = {
            ("GET", self._url("v2.0/.well-known/openid-configuration")): self._discovery,
            ("GET", self._url("discovery/v2.0/keys")): lambda _: httpx2.Response(
                200, json=self._jwks()
            ),
            ("POST", self._url("oauth2/v2.0/token")): self._token,
        }
        route = routes.get((request.method, url))
        if route is None:
            return httpx2.Response(404, json={"error": "not_found"})
        self.calls.append(url.rsplit("/", 1)[-1])
        return self.failures.run(request, route)

    def _discovery(self, _: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "issuer": self.issuer,
                "authorization_endpoint": self._url("oauth2/v2.0/authorize"),
                "token_endpoint": self._url("oauth2/v2.0/token"),
                "jwks_uri": self._url("discovery/v2.0/keys"),
                "response_modes_supported": ["query", "fragment", "form_post"],
                "id_token_signing_alg_values_supported": ["RS256"],
            },
        )

    def _token(self, request: httpx2.Request) -> httpx2.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode("ascii")).items()}

        def refuse(error: str) -> httpx2.Response:
            return httpx2.Response(
                400, json={"error": error, "error_description": f"AADSTS: {error}"}
            )

        if form.get("grant_type") != "authorization_code":
            return refuse("unsupported_grant_type")
        if form.get("client_id") != self.client_id or form.get("client_secret") != (
            self.client_secret
        ):
            return refuse("invalid_client")
        grant = self._grants.get(form.get("code", ""))
        if grant is None or grant.used:
            return refuse("invalid_grant")
        if grant.redirect_uri != form.get("redirect_uri") or grant.client_id != self.client_id:
            return refuse("invalid_grant")
        verifier = form.get("code_verifier", "")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant.challenge:
            return refuse("invalid_grant")
        grant.used = True
        token = self.token_override or self.id_token(grant.claims)
        return httpx2.Response(
            200,
            json={"token_type": "Bearer", "scope": "openid profile", "id_token": token},
        )
