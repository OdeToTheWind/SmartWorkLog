"""Roadmap 3.4: SSO with Google Workspace / Microsoft — claims checked, one-time state, no cross-company login."""
import sys
import time
from urllib.parse import parse_qs, urlparse

import jwt

from conftest import H

TENANT = "11111111-2222-3333-4444-555555555555"


def _env(monkeypatch):
    for k, v in {"GOOGLE_OAUTH_CLIENT_ID": "gid", "GOOGLE_OAUTH_CLIENT_SECRET": "gs", "MS_OAUTH_CLIENT_ID": "mid",
                 "MS_OAUTH_CLIENT_SECRET": "ms", "PUBLIC_BASE_URL": "https://api.example", "FRONTEND_URL": "https://app.example"}.items():
        monkeypatch.setenv(k, v)
    return sys.modules["sso"]


def _fake_provider(monkeypatch, sso, claims_fn):
    async def exchange(provider, tenant, code, verifier):
        st = exchange.last_state
        return {"id_token": jwt.encode(claims_fn(st), "x", algorithm="HS256")}
    monkeypatch.setattr(sso, "_exchange", exchange)
    return exchange


def _login(c, sso, ex, email):
    url = c.get("/api/sso/start", params={"email": email}).json()["url"]
    q = parse_qs(urlparse(url).query)
    ex.last_state = {"nonce": q["nonce"][0]}
    r = c.get(f"/api/sso/callback/{'google' if 'google' in url else 'microsoft'}",
              params={"state": q["state"][0], "code": "abc"}, follow_redirects=False)
    frag = parse_qs(urlparse(r.headers["location"]).fragment)
    return q, frag


def test_google_sso_flow_and_claim_checks(company, monkeypatch):
    c, adm = company["c"], H(company["admin"])
    sso = _env(monkeypatch)
    assert c.put("/api/sso/config", headers=adm, json={"provider": "google", "domains": ["not a domain"]}).status_code == 400
    assert c.put("/api/sso/config", headers=H(company["hr"]), json={"provider": "google", "domains": ["acme.com"]}).status_code == 403
    assert c.put("/api/sso/config", headers=adm, json={"provider": "google", "domains": ["acme.com"]}).status_code == 200
    assert c.get("/api/sso/discover", params={"email": "emp1@acme.com"}).json() == {"sso": True, "provider": "google", "required": False}
    assert c.get("/api/sso/discover", params={"email": "x@other.com"}).json() == {"sso": False}
    good = lambda st: {"iss": "https://accounts.google.com", "aud": "gid", "exp": time.time() + 300, "nonce": st["nonce"],
                       "hd": "acme.com", "email": "EMP1@acme.com", "email_verified": True}
    ex = _fake_provider(monkeypatch, sso, good)
    q, frag = _login(c, sso, ex, "emp1@acme.com")
    assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == ["https://api.example/api/sso/callback/google"]
    me = c.get("/api/auth/me", headers=H(frag["token"][0])).json()
    assert me["id"] == company["emp1_id"]
    # replaying the same state is refused
    r = c.get("/api/sso/callback/google", params={"state": q["state"][0], "code": "abc"}, follow_redirects=False)
    assert "error" in parse_qs(urlparse(r.headers["location"]).fragment)
    # personal Gmail (no hd), wrong audience, bad nonce, unverified email, unknown person → refused
    for bad in (lambda st: {**good(st), "hd": None}, lambda st: {**good(st), "aud": "someone-else"},
                lambda st: {**good(st), "nonce": "x"}, lambda st: {**good(st), "email_verified": False},
                lambda st: {**good(st), "email": "stranger@acme.com"}, lambda st: {**good(st), "exp": time.time() - 5}):
        ex = _fake_provider(monkeypatch, sso, bad)
        _, frag = _login(c, sso, ex, "emp1@acme.com")
        assert "error" in frag and "token" not in frag


def test_microsoft_needs_matching_tenant_and_enforce(company, monkeypatch):
    c, adm = company["c"], H(company["admin"])
    sso = _env(monkeypatch)
    assert c.put("/api/sso/config", headers=adm, json={"provider": "microsoft", "domains": ["acme.com"]}).status_code == 400
    assert c.put("/api/sso/config", headers=adm, json={"provider": "microsoft", "domains": ["acme.com"],
                                                       "tenant_id": TENANT, "enforce": True}).status_code == 200
    claims = lambda st, tid=TENANT: {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": "mid", "tid": tid,
                                     "exp": time.time() + 300, "nonce": st["nonce"], "preferred_username": "emp2@acme.com"}
    ex = _fake_provider(monkeypatch, sso, lambda st: claims(st, "99999999-2222-3333-4444-555555555555"))
    _, frag = _login(c, sso, ex, "emp2@acme.com")
    assert "error" in frag  # another tenant's account claiming our domain
    ex = _fake_provider(monkeypatch, sso, claims)
    _, frag = _login(c, sso, ex, "emp2@acme.com")
    assert "token" in frag
    # enforce: passwords off except for Super Admins (break-glass)
    r = c.post("/api/auth/login", json={"email": "emp2@acme.com", "password": "password-123"})
    assert r.status_code == 403 and "Microsoft" in r.json()["detail"]
    assert c.post("/api/auth/login", json={"email": "admin@acme.com", "password": "password-123"}).status_code == 200


def test_domain_cannot_be_claimed_by_two_workspaces(company, monkeypatch):
    c, adm = company["c"], H(company["admin"])
    _env(monkeypatch)
    c.put("/api/sso/config", headers=adm, json={"provider": "google", "domains": ["acme.com"]})
    other = c.post("/api/auth/register-company", json={"company_name": "Evil", "admin_name": "E", "admin_email": "e@evil.example",
                                                         "admin_password": "password-123"}).json()["token"]
    r = c.put("/api/sso/config", headers=H(other), json={"provider": "google", "domains": ["acme.com"]})
    assert r.status_code == 409
