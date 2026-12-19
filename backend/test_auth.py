import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from starlette.requests import Request

import auth

PROJECT_URL = "https://example.supabase.co"
USER_ID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def signing_keys(monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    monkeypatch.setenv("SUPABASE_URL", PROJECT_URL)
    monkeypatch.setenv("SUPABASE_JWT_AUDIENCE", "authenticated")
    monkeypatch.setattr(auth, "_signing_key", lambda token, base_url: public_key)
    return private_key


def make_token(private_key, **overrides):
    claims = {
        "sub": USER_ID,
        "email": "Person@Gmail.com",
        "role": "authenticated",
        "aud": "authenticated",
        "iss": f"{PROJECT_URL}/auth/v1",
        "iat": int(time.time()),
        "exp": int(time.time()) + 120,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="ES256", headers={"kid": "test-key"})


def request_with(token=None):
    headers = []
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    return Request({"type": "http", "method": "GET", "headers": headers})


def test_current_user_accepts_valid_supabase_jwt(signing_keys):
    user = auth.current_user(request_with(make_token(signing_keys)))
    assert user.id == USER_ID
    assert isinstance(user.id, str)
    assert user.email == "person@gmail.com"


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 10},
        {"iss": "https://wrong.supabase.co/auth/v1"},
        {"aud": "wrong-audience"},
        {"role": "anon"},
        {"is_anonymous": True},
    ],
)
def test_current_user_rejects_invalid_claims(signing_keys, claims):
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with(make_token(signing_keys, **claims)))
    assert exc.value.status_code == 401


def test_current_user_rejects_bad_signature(signing_keys):
    token = make_token(signing_keys).split(".")
    token[2] = "invalid-signature"
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with(".".join(token)))
    assert exc.value.status_code == 401


def test_current_user_requires_bearer_token():
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with())
    assert exc.value.status_code == 401


def test_current_user_rejects_non_gmail_account(signing_keys):
    token = make_token(signing_keys, email="person@example.com")
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with(token))
    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "email",
    [None, 42, "", "@gmail.com", "a@@gmail.com", "a@ gmail.com", " a@gmail.com", "a@gmail.com ", "a@gmail.com.example"],
)
def test_gmail_validator_rejects_malformed_values(email):
    assert not auth.is_allowed_email(email)


def test_gmail_validator_accepts_only_gmail_domain():
    assert auth.is_allowed_email("User+tag@GMAIL.com")
    assert not auth.is_allowed_email("User@gmail.com.example")


def test_jwks_outage_is_service_unavailable(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", PROJECT_URL)
    monkeypatch.setattr(
        auth,
        "_signing_key",
        lambda token, base_url: (_ for _ in ()).throw(auth.PyJWKClientConnectionError("offline")),
    )
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with("opaque-token"))
    assert exc.value.status_code == 503


def test_missing_supabase_url_is_service_unavailable(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    with pytest.raises(HTTPException) as exc:
        auth.current_user(request_with("opaque-token"))
    assert exc.value.status_code == 503
