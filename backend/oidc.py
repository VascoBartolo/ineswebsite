"""OpenID Connect sign-in with Microsoft Entra External ID: authorization code flow
with PKCE, state and nonce, and ID-token checks against the tenant's JWKS."""
import os
from urllib.parse import urlencode

import requests
from authlib.common.security import generate_token
from authlib.integrations.requests_client import OAuth2Session
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

AUTHORITY = os.environ.get("OIDC_AUTHORITY", "").rstrip("/")
CLIENT_ID = os.environ.get("OIDC_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("OIDC_CLIENT_SECRET", "")
SITE_URL = os.environ.get("SITE_URL", "https://inesbandarranutricao.com").rstrip("/")
REDIRECT_URI = SITE_URL + "/api/auth/callback"
SCOPE = "openid profile email"
TIMEOUT = 10

_cache = {}


class OIDCError(Exception):
    pass


def enabled():
    return bool(AUTHORITY and CLIENT_ID and CLIENT_SECRET)


def _metadata():
    if "metadata" not in _cache:
        r = requests.get(AUTHORITY + "/.well-known/openid-configuration", timeout=TIMEOUT)
        r.raise_for_status()
        _cache["metadata"] = r.json()
    return _cache["metadata"]


def _jwks(refresh=False):
    if refresh or "jwks" not in _cache:
        r = requests.get(_metadata()["jwks_uri"], timeout=TIMEOUT)
        r.raise_for_status()
        _cache["jwks"] = KeySet.import_key_set(r.json())
    return _cache["jwks"]


def _signing_keys(guest):
    keys = _jwks()
    if guest.headers().get("kid") not in {k.kid for k in keys.keys}:
        keys = _jwks(refresh=True)  # the tenant rolled its signing key
    return keys


def _session():
    return OAuth2Session(CLIENT_ID, CLIENT_SECRET, scope=SCOPE, redirect_uri=REDIRECT_URI,
                         code_challenge_method="S256", default_timeout=TIMEOUT)


def authorization_url():
    """(url, state, nonce, code_verifier) for a fresh sign-in."""
    nonce, verifier = generate_token(32), generate_token(48)
    # prompt=login: a fresh password and email code at every sign-in, even with a live Entra session.
    url, state = _session().create_authorization_url(
        _metadata()["authorization_endpoint"], code_verifier=verifier, nonce=nonce,
        prompt="login", ui_locales="pt-PT")
    return url, state, nonce, verifier


def _fetch_token(code, verifier):
    return _session().fetch_token(_metadata()["token_endpoint"], code=code, code_verifier=verifier)


def validate_id_token(id_token, nonce):
    """The ID token's claims, if its signature, issuer, audience, expiry and nonce hold."""
    try:
        token = jwt.decode(id_token, _signing_keys, algorithms=["RS256"])
        jwt.JWTClaimsRegistry(
            leeway=60,
            iss={"essential": True, "value": _metadata()["issuer"]},
            aud={"essential": True, "value": CLIENT_ID},
            exp={"essential": True},
            nonce={"essential": True, "value": nonce},
        ).validate(token.claims)
    except (JoseError, ValueError, requests.RequestException) as e:
        raise OIDCError(f"invalid id token: {type(e).__name__}") from e
    return token.claims


def complete(code, verifier, nonce):
    """Exchange the authorization code and return the validated ID-token claims."""
    try:
        token = _fetch_token(code, verifier)
    except Exception as e:  # network or token-endpoint error; detail stays in the log
        raise OIDCError(f"token exchange failed: {type(e).__name__}") from e
    id_token = token.get("id_token") if isinstance(token, dict) else None
    if not id_token:
        raise OIDCError("no id token")
    return validate_id_token(id_token, nonce)


def end_session_url(post_logout_redirect_uri):
    """The tenant's sign-out URL, or None when it can't be had."""
    if not enabled():
        return None
    try:
        endpoint = _metadata().get("end_session_endpoint")
    except requests.RequestException:
        return None
    if not endpoint:
        return None
    return endpoint + "?" + urlencode({"post_logout_redirect_uri": post_logout_redirect_uri})
