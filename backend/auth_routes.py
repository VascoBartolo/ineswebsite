"""Sign-in with Microsoft Entra External ID. Admin only for now: a token carrying
the `admin` app role gets the existing admin session cookie. Every other outcome
returns to /admin with a short `login_error` code and no cookie."""
import hmac
import logging
from urllib.parse import urlparse

import requests
from flask import Blueprint, current_app, jsonify, redirect, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import auth
import oidc

logger = logging.getLogger("ibnutricao")

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")

ADMIN_HOME = "/admin"
# State, nonce and PKCE verifier ride in a signed cookie between start and callback.
# Lax, not Strict: the callback is a top-level navigation back from the tenant.
FLOW_COOKIE = "oidc_flow"
FLOW_PATH = "/api/auth"
FLOW_MAX_AGE = 600
_FLOW_SALT = "ib-oidc-flow"


def _flow_serializer():
    return URLSafeTimedSerializer(current_app.config["ADMIN_TOKEN_SECRET"], salt=_FLOW_SALT)


def safe_next(value):
    """`value` if it is a path on this site, else the admin home."""
    if (not isinstance(value, str) or not value.startswith("/") or value.startswith("//")
            or "\\" in value or any(ord(c) < 0x21 or ord(c) == 0x7f for c in value)):
        return ADMIN_HOME
    parsed = urlparse(value)
    return ADMIN_HOME if parsed.scheme or parsed.netloc else value


def _not_configured():
    return jsonify({"error": "oidc_not_configured",
                    "message": "O início de sessão com Microsoft não está configurado."}), 503


def _fail(code):
    resp = redirect(f"{ADMIN_HOME}?login_error={code}")
    resp.delete_cookie(FLOW_COOKIE, path=FLOW_PATH)
    return resp


@auth_bp.route("/start")
def start():
    if not oidc.enabled():
        return _not_configured()
    try:
        url, state, nonce, verifier = oidc.authorization_url()
    except requests.RequestException as e:
        logger.error("Entra discovery failed: %s", e)
        return _fail("provider_error")
    flow = _flow_serializer().dumps({"state": state, "nonce": nonce, "verifier": verifier,
                                     "next": safe_next(request.args.get("next"))})
    resp = redirect(url)
    resp.set_cookie(FLOW_COOKIE, flow, max_age=FLOW_MAX_AGE, path=FLOW_PATH, httponly=True,
                    secure=current_app.config.get("ADMIN_COOKIE_SECURE", True), samesite="Lax")
    return resp


@auth_bp.route("/callback")
def callback():
    if not oidc.enabled():
        return _not_configured()
    if request.args.get("error"):
        # Cancelled, or refused by the tenant. error_description is not logged: it can carry an email.
        logger.warning("Entra sign-in returned error=%r", request.args.get("error")[:64])
        return _fail("provider_error")
    try:
        flow = _flow_serializer().loads(request.cookies.get(FLOW_COOKIE, ""), max_age=FLOW_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return _fail("expired")
    if not hmac.compare_digest(request.args.get("state", "").encode(), str(flow.get("state", "")).encode()):
        logger.warning("Entra sign-in refused: state mismatch")
        return _fail("invalid")
    code = request.args.get("code")
    if not code:
        return _fail("invalid")
    try:
        claims = oidc.complete(code, flow["verifier"], flow["nonce"])
    except oidc.OIDCError as e:
        logger.warning("Entra sign-in refused: %s", e)
        return _fail("invalid")

    roles = claims.get("roles")
    if not isinstance(roles, list) or "admin" not in roles:
        logger.warning("Entra sign-in refused: no admin role")
        return _fail("no_access")
    resp = redirect(safe_next(flow.get("next")))
    resp.delete_cookie(FLOW_COOKIE, path=FLOW_PATH)
    return auth.set_auth_cookie(resp, auth.issue_token(via="entra"))
