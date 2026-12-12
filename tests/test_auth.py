from __future__ import annotations

import time

import jwt
import pytest

from fincrime.auth import policy
from fincrime.auth.tokens import TokenError, issue_token, validate_token


def test_valid_token_round_trip(users):
    p = validate_token(issue_token(users["USR-003"]))
    assert p.user_id == "USR-003" and p.roles == ("analyst_l2",) and p.pii_access


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "api://someone-else"},
        {"iss": "https://evil.example/v2.0"},
        {"tid": "other-tenant"},
        {"exp": int(time.time()) - 10},
        {"nbf": int(time.time()) + 600},
    ],
)
def test_rejects_bad_claims(users, overrides):
    with pytest.raises(TokenError):
        validate_token(issue_token(users["USR-001"], **overrides))


def test_rejects_tampered_and_unsigned_tokens(users):
    token = issue_token(users["USR-001"])
    head, body, sig = token.split(".")
    with pytest.raises(TokenError):
        validate_token(f"{head}.{body}.{sig[::-1]}")
    unsigned = jwt.encode({"oid": "USR-004", "roles": ["mlro"]}, key=None, algorithm="none")
    with pytest.raises(TokenError):
        validate_token(unsigned)
    with pytest.raises(TokenError):
        validate_token(jwt.encode({"oid": "x"}, "secret", algorithm="HS256"))


def test_rbac_permissions(users):
    l1 = validate_token(issue_token(users["USR-001"]))
    admin = validate_token(issue_token(users["USR-006"]))
    assert "cases:create" in policy.permissions(l1) and "cases:decide" not in policy.permissions(l1)
    assert "customers:read" not in policy.permissions(admin)
    with pytest.raises(policy.PermissionDenied):
        policy.require(admin, "customers:read")


def test_mask_name():
    assert policy.mask_name("Olivia Bennett") == "O***** B******"
