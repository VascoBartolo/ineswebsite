import time
from datetime import datetime, timezone
from functools import wraps

from flask import current_app, request, jsonify
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.security import check_password_hash

COOKIE_NAME = "admin_token"
COOKIE_PATH = "/api/admin"
TOKEN_MAX_AGE = 60 * 60 * 24 * 7  # 7 days since the last renewal
TOKEN_RENEW_AFTER = 60 * 60 * 24  # re-issue at most once a day
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # sign in again 30 days after the last real sign-in, however active
_SALT = "ib-admin-session"

# Booking-action links in the nutritionist's email are clicked without a login
# session, so each link carries a signed, time-limited token that binds the booking
# reference to a single action. The signature (over ADMIN_TOKEN_SECRET) is the
# authorization: unguessable, tamper-evident and expiring. A distinct salt keeps
# these tokens from ever being accepted as admin-session cookies.
_BOOKING_ACTION_SALT = "ib-booking-action"
BOOKING_ACTION_MAX_AGE = 60 * 60 * 24 * 7  # 7 days
BOOKING_ACTIONS = ("confirm", "revise")

# Small fixed delay on failed logins to blunt brute-force.
LOGIN_FAIL_DELAY = 0.4


def _serializer():
    secret = current_app.config.get("ADMIN_TOKEN_SECRET") or ""
    return URLSafeTimedSerializer(secret, salt=_SALT)


def _booking_action_serializer():
    secret = current_app.config.get("ADMIN_TOKEN_SECRET") or ""
    return URLSafeTimedSerializer(secret, salt=_BOOKING_ACTION_SALT)


def sign_booking_action(reference, action):
    """Signed token authorizing `action` on the booking `reference`."""
    if action not in BOOKING_ACTIONS:
        raise ValueError(f"unknown booking action: {action}")
    return _booking_action_serializer().dumps({"ref": reference, "action": action})


_PAY_LINK_SALT = "ib-pay-link"


def _pay_link_serializer():
    secret = current_app.config.get("ADMIN_TOKEN_SECRET") or ""
    return URLSafeTimedSerializer(secret, salt=_PAY_LINK_SALT)


def sign_pay_link(reference, version):
    """The client's pay link. No expiry of its own: the booking's payment deadline
    decides, and a newer version (the admin reissuing it) invalidates it."""
    return _pay_link_serializer().dumps({"ref": reference, "v": version})


def verify_pay_link(token):
    """Return {"ref", "v"} for a genuine pay-link token, else None."""
    if not token:
        return None
    try:
        data = _pay_link_serializer().loads(token)
    except BadSignature:
        return None
    if not isinstance(data, dict) or not data.get("ref") or not isinstance(data.get("v"), int):
        return None
    return {"ref": data["ref"], "v": data["v"]}


def verify_booking_action(token, max_age=BOOKING_ACTION_MAX_AGE):
    """Return {"ref", "action"} for a valid token, else None."""
    if not token:
        return None
    try:
        data = _booking_action_serializer().loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    ref, action = data.get("ref"), data.get("action")
    if not ref or action not in BOOKING_ACTIONS:
        return None
    return {"ref": ref, "action": action}


def verify_password(password):
    stored = current_app.config.get("ADMIN_PASSWORD_HASH") or ""
    if not stored or not password:
        return False
    return check_password_hash(stored, password)


def password_login_enabled():
    # Production is where the cookie is Secure (the default); local dev and tests
    # run over http with ADMIN_COOKIE_SECURE=false. ADMIN_PASSWORD_LOGIN=1 is the
    # production fallback for when Entra is down or Inês is locked out.
    return (current_app.config.get("ADMIN_PASSWORD_LOGIN", False)
            or not current_app.config.get("ADMIN_COOKIE_SECURE", True))


def issue_token(via=None, since=None):
    """`via` records how the admin signed in ("entra"), so logout can end that session too.
    `since` is when she last signed in for real; renewals carry it over unchanged."""
    data = {"role": "admin", "since": since or int(time.time())}
    if via:
        data["via"] = via
    return _serializer().dumps(data)


def token_data(token, max_age=TOKEN_MAX_AGE):
    """The payload of a valid admin token, else {}."""
    try:
        data = _serializer().loads(token or "", max_age=max_age)
    except (BadSignature, SignatureExpired):
        return {}
    if not isinstance(data, dict) or data.get("role") != "admin":
        return {}
    # Tokens from before the 30-day limit carry no `since`; their next renewal starts the clock.
    if data.get("since") and time.time() - data["since"] > SESSION_MAX_AGE:
        return {}
    return data


def verify_token(token, max_age=TOKEN_MAX_AGE):
    return bool(token_data(token, max_age))


def token_needs_renewal(token):
    """True for a valid admin token issued more than TOKEN_RENEW_AFTER ago."""
    if not verify_token(token):
        return False
    try:
        data, issued = _serializer().loads(token, max_age=TOKEN_MAX_AGE, return_timestamp=True)
    except (BadSignature, SignatureExpired):
        return False
    if not isinstance(data, dict) or data.get("role") != "admin":
        return False
    return (datetime.now(timezone.utc) - issued).total_seconds() > TOKEN_RENEW_AFTER


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = request.cookies.get(COOKIE_NAME)
        if not verify_token(token):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapper


def set_auth_cookie(response, token):
    response.set_cookie(
        COOKIE_NAME, token,
        max_age=TOKEN_MAX_AGE, path=COOKIE_PATH,
        httponly=True, secure=current_app.config.get("ADMIN_COOKIE_SECURE", True),
        samesite="Strict",
    )
    return response


def clear_auth_cookie(response):
    response.set_cookie(
        COOKIE_NAME, "", max_age=0, path=COOKIE_PATH,
        httponly=True, secure=current_app.config.get("ADMIN_COOKIE_SECURE", True),
        samesite="Strict",
    )
    return response
