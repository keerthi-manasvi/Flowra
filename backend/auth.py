"""Verify Supabase access tokens using the project's public JWKS."""

import logging
import os
import threading
import uuid
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient, PyJWKClientConnectionError

log = logging.getLogger("forkcanvas.auth")

ALGORITHMS = ["ES256", "RS256", "EdDSA"]
ALLOWED_EMAIL_DOMAIN = "gmail.com"
DEFAULT_AUDIENCE = "authenticated"


@dataclass(frozen=True)
class User:
    id: str
    email: str


_clients: dict[str, PyJWKClient] = {}
_lock = threading.Lock()


def _base_url():
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    if not url:
        log.error("SUPABASE_URL is not set")
        raise HTTPException(503, "authentication is not configured")
    return url


def _signing_key(token, base_url):
    """Fetch and cache the signing key for the token's key ID."""
    with _lock:
        client = _clients.get(base_url)
        if client is None:
            client = _clients[base_url] = PyJWKClient(
                f"{base_url}/auth/v1/.well-known/jwks.json",
                cache_keys=True,
                lifespan=600,
                timeout=10,
            )
    return client.get_signing_key_from_jwt(token).key


def is_allowed_email(email):
    if not isinstance(email, str):
        return False
    if any(character.isspace() for character in email) or email.count("@") != 1:
        return False
    normalized = email.lower()
    local, domain = normalized.split("@")
    return bool(local) and domain == ALLOWED_EMAIL_DOMAIN


def _unauthorized(detail="invalid or missing credentials"):
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def current_user(request: Request) -> User:
    """FastAPI dependency; sync execution keeps blocking JWKS fetches off the event loop."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized()

    base = _base_url()
    audience = os.environ.get("SUPABASE_JWT_AUDIENCE", DEFAULT_AUDIENCE).strip() or DEFAULT_AUDIENCE
    try:
        key = _signing_key(token, base)
        claims = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=audience,
            issuer=f"{base}/auth/v1",
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except PyJWKClientConnectionError as exc:
        log.error("JWKS fetch failed: %s", exc)
        raise HTTPException(503, "authentication service unavailable")
    except jwt.PyJWTError as exc:
        log.info("token rejected: %s", exc)
        raise _unauthorized()

    if claims.get("role") != "authenticated" or claims.get("is_anonymous"):
        raise _unauthorized()
    try:
        user_id = str(uuid.UUID(str(claims["sub"])))
    except (KeyError, TypeError, ValueError):
        raise _unauthorized()

    email = claims.get("email")
    if not is_allowed_email(email):
        raise HTTPException(403, "only @gmail.com accounts are allowed")
    return User(user_id, email.strip().lower())
