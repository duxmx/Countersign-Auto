"""Signing people in with Microsoft: OpenID Connect, code flow with PKCE (M13).

Microsoft proves who someone is; the token grants nothing here. What this
module returns is an account, the tenant and object ID Microsoft vouched
for, and ``identities`` decides whether that account reaches a principal
(ADR-0020).

Every check on the ID token is made here, explicitly, so each has a test
(M13-REQ-03): the signature against the tenant's published keys with RS256
only, the issuer, the audience, the times, the nonce, the tenant, and that
the object ID is there. The code flow would allow trusting the token on the
strength of TLS alone, because it comes straight from the token endpoint;
I check the signature anyway, so a mistake elsewhere is still caught.

Calls to Microsoft go through ``HttpService`` under ADR-0011: the discovery
document and the key set change nothing and are retried; redeeming the code
changes something (a code works once), so a failure after sending is not
repeated.

Tested against ``tests/fakes/oidc.py``, which issues real RS256 tokens.
Only a live sign-in shows this agrees with Microsoft; see
``docs/sso-live-run.md``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import jwt
from pydantic import BaseModel, ConfigDict

from countersign.auth.identities import GUID, SignInAttempt
from countersign.config import Settings
from countersign.connectors.errors import ConnectorError
from countersign.connectors.http import HttpService, Transport, make_client
from countersign.connectors.registry import ConfigurationError

log = logging.getLogger(__name__)

AUTHORITY = "https://login.microsoftonline.com"
# The tenant every personal Microsoft account signs in through. Fixed by
# Microsoft; personal-account tokens carry it as ``tid``.
CONSUMERS_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
SCOPE = "openid profile"
ALGORITHM = "RS256"
# Clock difference tolerated between this machine and Microsoft.
LEEWAY = timedelta(seconds=60)
KEYS_TTL = timedelta(hours=24)
SERVICE = "microsoft sign-in"

# Environment variable -> Settings attribute.
OIDC_VARS = {
    "COUNTERSIGN_OIDC_TENANT_ID": "oidc_tenant_id",
    "COUNTERSIGN_OIDC_CLIENT_ID": "oidc_client_id",
    "COUNTERSIGN_OIDC_CLIENT_SECRET": "oidc_client_secret",
}


@dataclass(frozen=True)
class OidcConfig:
    """Where people sign in. ``tenant`` is a tenant's GUID, or ``consumers``
    for personal Microsoft accounts."""

    tenant: str
    client_id: str
    client_secret: str = field(repr=False)

    @property
    def tenant_id(self) -> str:
        """The ``tid`` every token must carry."""
        return CONSUMERS_TENANT_ID if self.tenant == "consumers" else self.tenant

    @property
    def issuer(self) -> str:
        return f"{AUTHORITY}/{self.tenant_id}/v2.0"

    @property
    def discovery_url(self) -> str:
        return f"{AUTHORITY}/{self.tenant}/v2.0/.well-known/openid-configuration"


def oidc_config(settings: Settings) -> OidcConfig | None:
    """Single sign-on's settings: None when none of the variables is set
    (people sign in with a key, the demo mode), and a ``ConfigurationError``
    naming what is missing when only some are (M13-REQ-01)."""
    values = {name: getattr(settings, attr) for name, attr in OIDC_VARS.items()}
    missing = [name for name, value in values.items() if not value]
    if len(missing) == len(values):
        return None
    if missing:
        raise ConfigurationError(
            f"single sign-on is partly configured; also set {', '.join(missing)}, "
            "or unset the rest to sign in with keys"
        )
    tenant = values["COUNTERSIGN_OIDC_TENANT_ID"].strip().lower()
    if tenant != "consumers" and not GUID.fullmatch(tenant):
        # ``common`` and ``organizations`` would accept any tenant's
        # accounts and turn the issuer check into a pattern (M13-REQ-01d).
        raise ConfigurationError(
            "COUNTERSIGN_OIDC_TENANT_ID must be one tenant's ID (a GUID), or consumers "
            "for personal Microsoft accounts"
        )
    return OidcConfig(
        tenant=tenant,
        client_id=values["COUNTERSIGN_OIDC_CLIENT_ID"].strip(),
        client_secret=values["COUNTERSIGN_OIDC_CLIENT_SECRET"],
    )


class SignInFailed(Exception):
    """Microsoft could not complete the sign-in: unreachable, the code was
    refused, or an answer was not in the documented shape. The person can
    try again; nothing was started."""


class TokenRefused(Exception):
    """The ID token failed a check. ``check`` names which, for the log; the
    message a person sees is the same for every check."""

    def __init__(self, check: str) -> None:
        super().__init__("the sign-in could not be verified")
        self.check = check


@dataclass(frozen=True)
class VerifiedAccount:
    """The Microsoft account a valid ID token vouches for."""

    tenant_id: str
    object_id: str
    # For people to read; never used to decide anything.
    username: str


class _Discovery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


class _TokenResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id_token: str


def code_challenge(verifier: str) -> str:
    """PKCE S256: base64url of SHA-256 of the verifier, unpadded (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


_JWT_CHECKS: tuple[tuple[type[jwt.InvalidTokenError], str], ...] = (
    (jwt.ExpiredSignatureError, "expired"),
    (jwt.ImmatureSignatureError, "not yet valid"),
    (jwt.InvalidAudienceError, "audience"),
    (jwt.InvalidIssuerError, "issuer"),
    (jwt.InvalidSignatureError, "signature"),
    (jwt.InvalidAlgorithmError, "algorithm"),
    (jwt.MissingRequiredClaimError, "missing claim"),
    (jwt.InvalidIssuedAtError, "issued at"),
    (jwt.DecodeError, "malformed"),
)


class Provider:
    """Microsoft, as seen by the dashboard. Builds the sign-in URL, redeems
    the code it sends back, and checks the ID token."""

    def __init__(
        self,
        config: OidcConfig,
        http: HttpService,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.config = config
        self._http = http
        self._clock = clock
        self._discovery: _Discovery | None = None
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_fetched: datetime | None = None
        # The dashboard serves requests on worker threads; one fetch at a
        # time keeps two sign-ins from racing to refresh the same cache.
        self._lock = threading.RLock()

    # Microsoft's published settings and keys --------------------------------

    def _endpoints(self) -> _Discovery:
        with self._lock:
            return self._endpoints_locked()

    def _endpoints_locked(self) -> _Discovery:
        if self._discovery is None:
            response = self._call("discovery", "GET", self.config.discovery_url)
            found = self._parse(_Discovery, response, "discovery")
            if found.issuer != self.config.issuer:
                raise SignInFailed(
                    f"Microsoft names its issuer {found.issuer!r}, not {self.config.issuer!r};"
                    " check COUNTERSIGN_OIDC_TENANT_ID"
                )
            for url in (found.authorization_endpoint, found.token_endpoint, found.jwks_uri):
                if not url.startswith(f"{AUTHORITY}/"):
                    raise SignInFailed(f"discovery points outside {AUTHORITY}")
            self._discovery = found
        return self._discovery

    def _fetch_keys(self) -> None:
        response = self._call("signing keys", "GET", self._endpoints().jwks_uri)
        try:
            keys = jwt.PyJWKSet.from_dict(self._http.json(response, "signing keys")).keys
        except (jwt.PyJWKSetError, jwt.InvalidKeyError) as exc:
            raise SignInFailed("Microsoft's signing keys could not be read") from exc
        self._keys = {key.key_id: key for key in keys if key.key_id}
        self._keys_fetched = self._clock()

    def _signing_key(self, kid: str) -> jwt.PyJWK:
        with self._lock:
            return self._signing_key_locked(kid)

    def _signing_key_locked(self, kid: str) -> jwt.PyJWK:
        stale = self._keys_fetched is None or self._clock() - self._keys_fetched >= KEYS_TTL
        if stale:
            self._fetch_keys()
        if kid not in self._keys and not stale:
            # Microsoft rotates its keys; a token signed with a new one is
            # the cue to fetch them again, once (M13-REQ-03e).
            self._fetch_keys()
        if kid not in self._keys:
            raise TokenRefused("unknown signing key")
        return self._keys[kid]

    # The flow ---------------------------------------------------------------

    def authorize_url(self, attempt: SignInAttempt, redirect_uri: str) -> str:
        """Where to send the browser to sign in (M13-REQ-02a)."""
        query = urlencode(
            {
                "client_id": self.config.client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                # The code comes back in the query of a top-level GET, which
                # the attempt cookie (SameSite=Lax) accompanies. form_post
                # would be a cross-site POST the origin check refuses.
                "response_mode": "query",
                "scope": SCOPE,
                "state": attempt.state,
                "nonce": attempt.nonce,
                "code_challenge": code_challenge(attempt.code_verifier),
                "code_challenge_method": "S256",
            }
        )
        return f"{self._endpoints().authorization_endpoint}?{query}"

    def redeem(self, code: str, attempt: SignInAttempt, redirect_uri: str) -> VerifiedAccount:
        """Exchange the code Microsoft sent back for an ID token, and check
        it. Raises ``SignInFailed`` or ``TokenRefused``."""
        response = self._call(
            "redeem code",
            "POST",
            self._endpoints().token_endpoint,
            changes_state=True,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "code_verifier": attempt.code_verifier,
                "scope": SCOPE,
            },
        )
        token = self._parse(_TokenResponse, response, "redeem code").id_token
        return self.validate(token, nonce=attempt.nonce)

    def validate(self, id_token: str, *, nonce: str) -> VerifiedAccount:
        """The account an ID token vouches for, or ``TokenRefused`` naming
        the first check it failed (M13-REQ-03)."""
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.DecodeError as exc:
            raise TokenRefused("malformed") from exc
        if header.get("alg") != ALGORITHM:
            # Checked before any key is chosen: ``none``, or HS256 keyed
            # with the public key, never reaches a verifier.
            raise TokenRefused("algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise TokenRefused("no key id")
        key = self._signing_key(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key,
                algorithms=[ALGORITHM],
                audience=self.config.client_id,
                issuer=self.config.issuer,
                leeway=LEEWAY,
                options={"require": ["exp", "iat", "nbf", "iss", "aud", "nonce", "tid", "oid"]},
            )
        except jwt.InvalidTokenError as exc:
            for kind, check in _JWT_CHECKS:
                if isinstance(exc, kind):
                    raise TokenRefused(check) from exc
            raise TokenRefused("invalid") from exc
        token_nonce = claims["nonce"]
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), nonce.encode("utf-8")
        ):
            raise TokenRefused("nonce")
        if claims["tid"] != self.config.tenant_id:
            raise TokenRefused("tenant")
        object_id = claims["oid"]
        if not isinstance(object_id, str) or not GUID.fullmatch(object_id):
            raise TokenRefused("object id")
        username = claims.get("preferred_username")
        if not isinstance(username, str) or not username.strip():
            username = object_id
        return VerifiedAccount(
            tenant_id=claims["tid"], object_id=object_id, username=_printable(username)
        )

    # Plumbing ---------------------------------------------------------------

    def _call(
        self,
        operation: str,
        method: str,
        url: str,
        *,
        changes_state: bool = False,
        data: dict[str, str] | None = None,
    ) -> Any:
        try:
            return self._http.call(operation, method, url, changes_state=changes_state, data=data)
        except ConnectorError as exc:
            raise SignInFailed(str(exc)) from exc

    def _parse(self, model: type[Any], response: Any, operation: str) -> Any:
        try:
            return self._http.parse(model, self._http.json(response, operation), operation)
        except ConnectorError as exc:
            raise SignInFailed(str(exc)) from exc


_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f]")


def _printable(text: str) -> str:
    """A user name as it may be shown and logged: no control characters,
    and short enough for a line."""
    return _UNPRINTABLE.sub("", text)[:256]


def build_provider(config: OidcConfig, *, transport: Transport | None = None) -> Provider:
    """A Provider that talks to Microsoft. ``transport`` is for tests only."""
    return Provider(config, HttpService(SERVICE, make_client(transport=transport)))
