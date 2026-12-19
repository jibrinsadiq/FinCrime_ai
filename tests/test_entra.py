"""Stretch S.1: real Entra ID tokens (AUTH_MODE=entra) and the MSAL sign-in helper, with a fake tenant key."""

from __future__ import annotations

import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from fincrime.auth import tokens
from fincrime.config import get_settings

TENANT = "11111111-2222-3333-4444-555555555555"
API_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
AUDIENCE = f"api://{API_ID}"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def entra(env, monkeypatch):
    for k, v in {
        "AUTH_MODE": "entra",
        "AUTH_TENANT_ID": TENANT,
        "AUTH_AUDIENCE": AUDIENCE,
        "ENTRA_API_CLIENT_ID": API_ID,
        "ENTRA_UI_CLIENT_ID": "ui-client",
        "ENTRA_UI_CLIENT_SECRET": "ui-secret",
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    monkeypatch.setattr(tokens, "_entra_signing_key", lambda token, s: KEY.public_key())
    yield
    get_settings.cache_clear()


def entra_token(key=KEY, **over) -> str:
    now = int(time.time())
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": AUDIENCE,
        "tid": TENANT,
        "oid": str(uuid.uuid4()),
        "name": "Real Person",
        "preferred_username": "real.person@example.com",
        "roles": ["analyst_l2"],
        "scp": "Cases.Read Cases.Create",
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
        "ver": "2.0",
    }
    claims.update(over)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "tenant-key"})


def test_valid_entra_token_and_audience_forms(entra):
    s = get_settings()
    p = tokens.validate_token(entra_token(), s)
    assert p.roles == ("analyst_l2",) and p.email == "real.person@example.com"
    assert p.region == "none" and not p.pii_access  # ABAC comes from the users table, not the token
    assert tokens.validate_token(entra_token(aud=API_ID), s).user_id  # v2 tokens may use the client id


@pytest.mark.parametrize(
    "bad",
    [
        {"aud": "api://someone-else"},
        {"iss": "https://login.microsoftonline.com/other/v2.0"},
        {"tid": "99999999-0000-0000-0000-000000000000"},
        {"exp": int(time.time()) - 10},
        {"ver": "1.0"},
    ],
)
def test_entra_token_rejections(entra, bad):
    with pytest.raises(tokens.TokenError):
        tokens.validate_token(entra_token(**bad), get_settings())


def test_entra_rejects_wrong_signature_and_local_tokens(entra, users):
    with pytest.raises(tokens.TokenError):
        tokens.validate_token(entra_token(key=OTHER), get_settings())
    local = tokens.issue_token(users["USR-004"])  # mock-issuer token must not pass in entra mode
    with pytest.raises(tokens.TokenError):
        tokens.validate_token(local, get_settings())


def test_api_fills_abac_from_users_table(entra, client, db):
    from fincrime.cli import main as cli

    oid = str(uuid.uuid4())
    unknown = client.get("/me", headers={"Authorization": f"Bearer {entra_token(oid=oid)}"}).json()
    assert unknown["region"] == "none" and not unknown["pii_access"]
    assert (
        cli(
            [
                "entra-user",
                "--oid",
                oid,
                "--email",
                "real.person@example.com",
                "--name",
                "Real Person",
                "--region",
                "all",
                "--business-unit",
                "all",
                "--pii",
            ]
        )
        == 0
    )
    tok = entra_token(oid=oid, roles=["analyst_l2", "global_admin"])
    me = client.get("/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert (
        me["region"] == "all" and me["pii_access"] and me["roles"] == ["analyst_l2"]
    )  # unknown role dropped
    # match on e-mail when the oid is not registered
    by_mail = entra_token(oid=str(uuid.uuid4()), preferred_username="REAL.PERSON@example.com")
    assert client.get("/me", headers={"Authorization": f"Bearer {by_mail}"}).json()["region"] == "all"
    # the dev login is always off in entra mode
    assert client.post("/auth/dev-token", json={"user_id": "USR-004"}).status_code == 404

    from fincrime.db.models import User  # leave the shared test database's users as they were

    db.expire_all()
    db.delete(db.get(User, oid))
    db.commit()


def test_msal_flow_helpers(entra, monkeypatch):
    from fincrime.ui import entra as ui_entra

    class FakeApp:
        def initiate_auth_code_flow(self, scopes, redirect_uri):
            assert scopes == [f"{AUDIENCE}/Cases.Read", f"{AUDIENCE}/Cases.Create"]
            return {"state": "s1", "auth_uri": "https://login.microsoftonline.com/x?state=s1"}

        def acquire_token_by_auth_code_flow(self, flow, query, scopes):
            assert flow["state"] == query["state"]
            return {"access_token": "tok"} if query.get("code") == "good" else {"error": "invalid_grant"}

    monkeypatch.setattr(ui_entra, "_app", lambda s: FakeApp())
    assert ui_entra.configured() == []
    assert ui_entra.start().startswith("https://login.microsoftonline.com/")
    assert ui_entra.finish({"state": "s1", "code": "good"}) == "tok"
    with pytest.raises(ValueError, match="expired"):
        ui_entra.finish({"state": "s1", "code": "good"})  # one use only
    ui_entra.start()
    with pytest.raises(ValueError, match="invalid_grant"):
        ui_entra.finish({"state": "s1", "code": "bad"})
