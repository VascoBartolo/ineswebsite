"""Entra sign-in with a fake tenant: signed tokens from a local key, no network."""
import time
from urllib.parse import parse_qs, urlparse

import pytest
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

import oidc
from auth_routes import safe_next
from conftest import TEST_PASSWORD

ISSUER = "https://tenant-id.ciamlogin.com/tenant-id/v2.0"
CLIENT_ID = "client-id-123"
METADATA = {
    "issuer": ISSUER,
    "authorization_endpoint": "https://ib.ciamlogin.com/tenant-id/oauth2/v2.0/authorize",
    "token_endpoint": "https://ib.ciamlogin.com/tenant-id/oauth2/v2.0/token",
    "end_session_endpoint": "https://ib.ciamlogin.com/tenant-id/oauth2/v2.0/logout",
    "jwks_uri": "https://ib.ciamlogin.com/tenant-id/discovery/v2.0/keys",
}
KEY = RSAKey.generate_key(2048, parameters={"kid": "k1"})
OTHER_KEY = RSAKey.generate_key(2048, parameters={"kid": "k1"})  # same kid, wrong key


def _public(*keys):
    return KeySet.import_key_set({"keys": [k.as_dict(private=False) for k in keys]})


@pytest.fixture
def entra(monkeypatch):
    def no_network(*a, **kw):
        raise AssertionError("network call in a test")
    monkeypatch.setattr(oidc.requests, "get", no_network)
    monkeypatch.setattr(oidc, "AUTHORITY", "https://ib.ciamlogin.com/tenant-id/v2.0")
    monkeypatch.setattr(oidc, "CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(oidc, "CLIENT_SECRET", "secret")
    monkeypatch.setattr(oidc, "_cache", {"metadata": METADATA, "jwks": _public(KEY)})
    issued = {}
    monkeypatch.setattr(oidc, "_fetch_token", lambda code, verifier: {"id_token": issued["token"]})
    return issued


def _token(nonce, key=KEY, kid="k1", **overrides):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "user-1", "iat": now, "exp": now + 600,
              "nonce": nonce, "roles": ["admin"], "email": "ines@example.com"}
    claims.update(overrides)
    return jwt.encode({"alg": "RS256", "kid": kid}, {k: v for k, v in claims.items() if v is not None}, key)


def _start(client, next_path=None):
    r = client.get("/api/auth/start", query_string={"next": next_path} if next_path else None)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["Location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"]
    assert q["redirect_uri"] == [oidc.REDIRECT_URI]
    assert q["prompt"] == ["login"] and q["scope"] == ["openid profile email"]
    return q["state"][0], q["nonce"][0]


def _sign_in(client, entra, state=None, **token_kw):
    real_state, nonce = _start(client, token_kw.pop("next_path", None))
    entra["token"] = _token(token_kw.pop("nonce", nonce), **token_kw)
    return client.get("/api/auth/callback", query_string={"code": "abc", "state": state or real_state})


def _refused(r, code):
    assert r.status_code == 302
    assert r.headers["Location"] == f"/admin?login_error={code}"
    assert "admin_token=" not in r.headers.get("Set-Cookie", "")


def test_valid_admin_token_gives_a_working_admin_cookie(client, entra):
    r = _sign_in(client, entra)
    assert r.status_code == 302 and r.headers["Location"] == "/admin"
    assert any(c.startswith("admin_token=") and "Path=/api/admin" in c
               for c in r.headers.getlist("Set-Cookie"))
    assert client.get("/api/admin/session").get_json()["authenticated"] is True
    assert client.get("/api/admin/bookings").status_code == 200


def test_logout_after_entra_ends_the_entra_session(client, entra):
    _sign_in(client, entra)
    url = client.post("/api/admin/logout").get_json()["logout_url"]
    assert url.startswith(METADATA["end_session_endpoint"] + "?post_logout_redirect_uri=")
    assert client.get("/api/admin/session").get_json()["authenticated"] is False


def test_logout_after_password_login_has_no_entra_url(client, entra):
    client.post("/api/admin/login", json={"password": TEST_PASSWORD})
    assert client.post("/api/admin/logout").get_json()["logout_url"] is None


@pytest.mark.parametrize("token_kw", [
    {"key": OTHER_KEY},                               # bad signature
    {"aud": "someone-else"},                          # wrong audience
    {"iss": "https://evil.ciamlogin.com/x/v2.0"},     # wrong issuer
    {"nonce": "not-the-nonce"},                       # wrong nonce
    {"exp": int(time.time()) - 3600},                 # expired
    {"nonce": None},                                  # nonce missing
], ids=["signature", "audience", "issuer", "nonce", "expired", "no-nonce"])
def test_bad_tokens_are_refused(client, entra, token_kw):
    _refused(_sign_in(client, entra, **token_kw), "invalid")


def test_state_mismatch_is_refused(client, entra):
    _refused(_sign_in(client, entra, state="forged-state"), "invalid")


def test_token_without_admin_role_is_refused(client, entra):
    _refused(_sign_in(client, entra, roles=["reader"]), "no_access")
    _refused(_sign_in(client, entra, roles=None), "no_access")


def test_provider_error_is_refused(client, entra):
    _start(client)
    _refused(client.get("/api/auth/callback", query_string={"error": "access_denied"}), "provider_error")


def test_callback_without_the_flow_cookie_is_refused(client, entra):
    entra["token"] = _token("n")
    _refused(client.get("/api/auth/callback", query_string={"code": "abc", "state": "s"}), "expired")


def test_callback_cannot_be_replayed(client, entra):
    r = _sign_in(client, entra)
    assert r.headers["Location"] == "/admin"
    client.post("/api/admin/logout")
    _refused(client.get("/api/auth/callback", query_string={"code": "abc", "state": "any"}), "expired")


def test_rolled_signing_key_is_fetched_once(client, entra, monkeypatch):
    new_key = RSAKey.generate_key(2048, parameters={"kid": "k2"})

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"keys": [new_key.as_dict(private=False)]}
    monkeypatch.setattr(oidc.requests, "get", lambda url, timeout: Resp())
    r = _sign_in(client, entra, key=new_key, kid="k2")
    assert r.headers["Location"] == "/admin"


def test_next_keeps_a_site_path(client, entra):
    r = _sign_in(client, entra, next_path="/admin?tab=stats")
    assert r.headers["Location"] == "/admin?tab=stats"


@pytest.mark.parametrize("value", [
    "//evil.com", "https://evil.com", "/\\evil.com", "/\t/evil.com", "\\\\evil.com",
    "javascript:alert(1)", "evil.com", "", None,
])
def test_next_open_redirects_are_ignored(value):
    assert safe_next(value) == "/admin"


def test_open_redirect_through_the_flow(client, entra):
    r = _sign_in(client, entra, next_path="//evil.com/admin")
    assert r.headers["Location"] == "/admin"


def test_not_configured_returns_503(client):
    assert not oidc.enabled()
    r = client.get("/api/auth/start")
    assert r.status_code == 503 and r.get_json()["error"] == "oidc_not_configured"
    assert client.get("/api/auth/callback").status_code == 503
    assert client.get("/api/admin/session").get_json()["entra"] is False


# ---- password login in production ----

def test_password_login_refused_in_production(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "ADMIN_COOKIE_SECURE", True)
    monkeypatch.setitem(app.config, "ADMIN_PASSWORD_LOGIN", False)
    r = client.post("/api/admin/login", json={"password": TEST_PASSWORD})
    assert r.status_code == 403 and r.get_json()["error"] == "password_login_disabled"
    assert "admin_token=" not in r.headers.get("Set-Cookie", "")
    assert client.get("/api/admin/session").get_json()["password_login"] is False


def test_password_login_accepted_in_production_with_the_fallback(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "ADMIN_COOKIE_SECURE", True)
    monkeypatch.setitem(app.config, "ADMIN_PASSWORD_LOGIN", True)
    r = client.post("/api/admin/login", json={"password": TEST_PASSWORD})
    assert r.status_code == 200 and "admin_token=" in r.headers.get("Set-Cookie", "")


def test_password_login_on_in_local_dev(client):
    assert client.get("/api/admin/session").get_json()["password_login"] is True


def test_renewed_cookie_keeps_the_entra_marker(app, client, monkeypatch):
    import auth
    from itsdangerous import TimestampSigner
    with monkeypatch.context() as m:
        m.setattr(TimestampSigner, "get_timestamp", lambda self: int(time.time() - 2 * 86400))
        old = auth.issue_token(via="entra")
    client.set_cookie("admin_token", old, path="/api/admin")
    r = client.get("/api/admin/session")
    new = next(c.split(";")[0].split("=", 1)[1] for c in r.headers.getlist("Set-Cookie")
               if c.startswith("admin_token="))
    assert new != old and auth.token_data(new)["via"] == "entra"


# ---- 30-day limit since the last real sign-in ----

def _cookie(r):
    return next(c.split(";")[0].split("=", 1)[1] for c in r.headers.getlist("Set-Cookie")
                if c.startswith("admin_token="))


def _issued_days_ago(monkeypatch, days, **kw):
    import auth
    from itsdangerous import TimestampSigner
    with monkeypatch.context() as m:
        m.setattr(TimestampSigner, "get_timestamp", lambda self: int(time.time() - days * 86400))
        return auth.issue_token(**kw)


def test_session_ends_30_days_after_sign_in_however_active(app, client):
    import auth
    token = auth.issue_token(via="entra", since=int(time.time() - 31 * 86400))  # renewed today
    client.set_cookie("admin_token", token, path="/api/admin")
    assert client.get("/api/admin/bookings").status_code == 401
    r = client.get("/api/admin/session")
    assert r.get_json()["authenticated"] is False and "admin_token=" not in r.headers.get("Set-Cookie", "")


def test_renewal_keeps_the_sign_in_time(app, client, monkeypatch):
    import auth
    since = int(time.time() - 10 * 86400)
    client.set_cookie("admin_token", _issued_days_ago(monkeypatch, 2, via="entra", since=since), path="/api/admin")
    assert auth.token_data(_cookie(client.get("/api/admin/session")))["since"] == since


def test_old_token_without_sign_in_time_still_works_and_starts_the_clock(app, client, monkeypatch):
    import auth
    from itsdangerous import TimestampSigner
    with monkeypatch.context() as m:
        m.setattr(TimestampSigner, "get_timestamp", lambda self: int(time.time() - 2 * 86400))
        legacy = auth._serializer().dumps({"role": "admin", "via": "entra"})
    client.set_cookie("admin_token", legacy, path="/api/admin")
    r = client.get("/api/admin/session")
    assert r.get_json()["authenticated"] is True
    assert time.time() - auth.token_data(_cookie(r))["since"] < 60
