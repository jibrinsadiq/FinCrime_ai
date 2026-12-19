"""Mock Entra ID token issuer and JWT access-token validation.

Locally we sign RS256 tokens with a key pair in .keys/ and give them the same claim shape as
Entra ID v2.0 access tokens (iss, aud, tid, oid, roles, scp ...). Validation checks signature,
issuer, audience, tenant, expiry and not-before, exactly as it would against Entra's JWKS.
Moving to real Entra means: validate against the tenant's JWKS URL instead of the local key.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from fincrime.config import Settings, get_settings

KID = "fincrime-local-1"
ALGORITHM = "RS256"
DEFAULT_SCOPES = "Cases.Read Cases.Create"


class TokenError(Exception):
    """Raised when an access token is missing or invalid."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    name: str
    roles: tuple[str, ...]
    region: str
    business_unit: str
    pii_access: bool
    pep_clearance: bool
    scopes: tuple[str, ...] = ()
    email: str = ""  # Entra preferred_username; used to find the user's ABAC attributes (S.1)

    @classmethod
    def from_claims(cls, c: dict[str, Any]) -> Principal:
        return cls(
            user_id=c["oid"],
            name=c.get("name", ""),
            roles=tuple(c.get("roles", [])),
            region=c.get("region", "none"),
            business_unit=c.get("business_unit", "none"),
            pii_access=bool(c.get("pii_access", False)),
            pep_clearance=bool(c.get("pep_clearance", False)),
            scopes=tuple(c.get("scp", "").split()),
        )


@lru_cache
def _keys(key_dir: str) -> tuple[bytes, bytes]:
    priv_path, pub_path = Path(key_dir) / "jwt_private.pem", Path(key_dir) / "jwt_public.pem"
    if not priv_path.exists():
        priv_path.parent.mkdir(parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        pub_path.write_bytes(
            key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )
    return priv_path.read_bytes(), pub_path.read_bytes()


def keys(settings: Settings | None = None) -> tuple[bytes, bytes]:
    settings = settings or get_settings()
    return _keys(str(settings.auth_key_dir))


def jwks(settings: Settings | None = None) -> dict[str, Any]:
    """Public key set in JWKS format (what Entra publishes at its discovery endpoint)."""
    _, pub = keys(settings)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(serialization.load_pem_public_key(pub)))
    jwk.update(kid=KID, use="sig", alg=ALGORITHM)
    return {"keys": [jwk]}


def issue_token(
    user: dict[str, Any],
    settings: Settings | None = None,
    lifetime_minutes: int | None = None,
    scopes: str = DEFAULT_SCOPES,
    **overrides: Any,
) -> str:
    """Issue an Entra-shaped access token for a mock user row (see the users table)."""
    settings = settings or get_settings()
    priv, _ = keys(settings)
    now = int(time.time())
    claims = {
        "iss": settings.auth_issuer,
        "aud": settings.auth_audience,
        "tid": settings.auth_tenant_id,
        "oid": user["user_id"],
        "sub": user["user_id"],
        "name": user["display_name"],
        "preferred_username": user["email"],
        "roles": list(user["roles"]),
        "scp": scopes,
        "iat": now,
        "nbf": now,
        "exp": now + 60 * (lifetime_minutes or settings.token_lifetime_minutes),
        "ver": "2.0",
        "uti": uuid.uuid4().hex,
        # Custom attributes used for ABAC (in Entra these come from directory extensions or groups).
        "region": user["region"],
        "business_unit": user["business_unit"],
        "pii_access": bool(user["pii_access"]),
        "pep_clearance": bool(user["pep_clearance"]),
    }
    claims.update(overrides)
    return jwt.encode(claims, priv, algorithm=ALGORITHM, headers={"kid": KID})


def validate_token(token: str, settings: Settings | None = None) -> Principal:
    settings = settings or get_settings()
    if settings.auth_mode == "entra":
        return validate_entra_token(token, settings)
    _, pub = keys(settings)
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != ALGORITHM or header.get("kid") != KID:
            raise TokenError("unexpected signing algorithm or key id")
        claims = jwt.decode(
            token,
            pub,
            algorithms=[ALGORITHM],
            audience=settings.auth_audience,
            issuer=settings.auth_issuer,
            options={"require": ["exp", "nbf", "iat", "oid", "tid"]},
        )
    except jwt.PyJWTError as e:
        raise TokenError(str(e)) from e
    if claims["tid"] != settings.auth_tenant_id:
        raise TokenError("token is from another tenant")
    return Principal.from_claims(claims)


# ----------------------------------------------------------------------------- stretch S.1: real Entra ID
@lru_cache
def _jwk_client(url: str) -> jwt.PyJWKClient:
    # Caches the tenant's signing keys; a new key id (key rollover) triggers one refetch.
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)


def _entra_signing_key(token: str, settings: Settings) -> Any:
    return _jwk_client(settings.entra_jwks_url).get_signing_key_from_jwt(token).key


def validate_entra_token(token: str, settings: Settings) -> Principal:
    """Validate a Microsoft Entra ID v2.0 access token issued to our API app registration.

    Checks signature (tenant JWKS), issuer, audience (Application ID URI or client id), tenant, expiry and
    not-before. Roles come from the app roles in the token. ABAC attributes are not in Entra tokens: the API
    fills them from the users table (see `api.main.get_principal`); until then they deny everything.
    """
    audiences = [a for a in (settings.auth_audience, settings.entra_api_client_id) if a]
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != ALGORITHM:
            raise TokenError("unexpected signing algorithm")
        claims = jwt.decode(
            token,
            _entra_signing_key(token, settings),
            algorithms=[ALGORITHM],
            audience=audiences,
            issuer=settings.auth_issuer,
            options={"require": ["exp", "nbf", "iat", "oid", "tid"]},
        )
    except jwt.PyJWTError as e:
        raise TokenError(str(e)) from e
    if claims["tid"] != settings.auth_tenant_id:
        raise TokenError("token is from another tenant")
    if claims.get("ver") not in (None, "2.0"):
        raise TokenError("expected a v2.0 access token (set accessTokenAcceptedVersion to 2)")
    return Principal(
        user_id=claims["oid"],
        name=claims.get("name", ""),
        roles=tuple(claims.get("roles", [])),
        region="none",
        business_unit="none",
        pii_access=False,
        pep_clearance=False,
        scopes=tuple(claims.get("scp", "").split()),
        email=claims.get("preferred_username", "") or claims.get("upn", ""),
    )
