"""Single sign-on with Google Workspace or Microsoft Entra ID (roadmap 3.4).

Owner setup, once for the whole service (docs/SSO.md): register an OAuth app with Google and/or Microsoft with the
redirect URL  {PUBLIC_BASE_URL}/api/sso/callback/{google|microsoft}  and set
    GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET
    MS_OAUTH_CLIENT_ID / MS_OAUTH_CLIENT_SECRET
Customer setup (Super Admin → Workspace → Single sign-on): provider, the company's email domains, and for Microsoft
the directory (tenant) id. Optionally "require SSO", which turns off passwords for everyone except Super Admins
(kept as a break-glass way in).

Security:
- Standard authorization-code flow with PKCE, a one-time `state` stored server-side (10 minutes) and a `nonce`.
- The ID token comes straight from the provider's token endpoint over TLS (OIDC Core 3.1.3.7), and we check its
  issuer, audience, expiry and nonce.
- Google: the `hd` (Workspace domain) claim must be one of the company's domains and the email verified.
  Microsoft: the `tid` claim must equal the company's tenant id — the email claim alone is never trusted.
- Only existing, active people of that company are signed in: SSO never creates accounts or crosses companies.
- The app token goes back in the URL fragment (#token=…), which browsers don't send to servers or logs.
"""
import base64
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

import server as core

api = core.api
TokenUser = core.TokenUser
log = core.log

PROVIDERS = {
    "google": {
        "auth": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "issuers": {"https://accounts.google.com", "accounts.google.com"},
        "id_env": "GOOGLE_OAUTH_CLIENT_ID", "secret_env": "GOOGLE_OAUTH_CLIENT_SECRET",
    },
    "microsoft": {
        "auth": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        "token": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        "issuers": {"https://login.microsoftonline.com/{tenant}/v2.0"},
        "id_env": "MS_OAUTH_CLIENT_ID", "secret_env": "MS_OAUTH_CLIENT_SECRET",
    },
}
STATE_MINUTES = 10
_DOMAIN = re.compile(r"^(?=.{3,253}$)([a-z0-9-]+\.)+[a-z]{2,}$")
_TENANT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _creds(provider: str):
    p = PROVIDERS[provider]
    return os.environ.get(p["id_env"], ""), os.environ.get(p["secret_env"], "")


def available() -> List[str]:
    return [k for k in PROVIDERS if all(_creds(k))]


def _redirect_uri(provider: str) -> str:
    base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not base:
        raise HTTPException(503, "PUBLIC_BASE_URL is not set on the server")
    return f"{base}/api/sso/callback/{provider}"


def _frontend() -> str:
    return os.environ.get("FRONTEND_URL", "").rstrip("/") or os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")


# ---------- company configuration ----------
class SsoConfigIn(BaseModel):
    provider: Optional[str] = None      # google | microsoft | None (off)
    domains: List[str] = []
    tenant_id: Optional[str] = None
    enforce: bool = False


@api.get("/sso/config")
async def get_config(u: TokenUser = Depends(core.require_roles("super_admin"))):
    c = await core.get_company(u.company_id)
    return {**((c or {}).get("sso") or {"provider": None, "domains": [], "tenant_id": None, "enforce": False}),
            "available_providers": available(), "redirect_uris": {k: _redirect_uri(k) for k in PROVIDERS}
            if os.environ.get("PUBLIC_BASE_URL") else {}}


@api.put("/sso/config")
async def set_config(body: SsoConfigIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    if body.provider is None:
        cfg = {"provider": None, "domains": [], "tenant_id": None, "enforce": False}
    else:
        if body.provider not in PROVIDERS:
            raise HTTPException(400, "provider must be google or microsoft")
        if body.provider not in available():
            raise HTTPException(400, f"{body.provider.title()} sign-in isn't set up on this server yet")
        domains = sorted({d.strip().lower().lstrip("@") for d in body.domains if d.strip()})
        if not domains or not all(_DOMAIN.match(d) for d in domains):
            raise HTTPException(400, "Give your company's email domain(s), e.g. acme.com")
        if body.provider == "microsoft" and not _TENANT.match((body.tenant_id or "").lower()):
            raise HTTPException(400, "Microsoft needs your directory (tenant) id — a GUID from the Entra admin centre")
        clash = await db.companies.find_one({"id": {"$ne": u.company_id}, "sso.domains": {"$in": domains}}, {"_id": 0, "id": 1})
        if clash:
            raise HTTPException(409, "One of those domains is already used for sign-in by another workspace — contact support")
        cfg = {"provider": body.provider, "domains": domains,
               "tenant_id": body.tenant_id.lower() if body.provider == "microsoft" else None,
               "enforce": bool(body.enforce)}
    before = (await core.get_company(u.company_id) or {}).get("sso")
    await db.companies.update_one({"id": u.company_id}, {"$set": {"sso": cfg}})
    await core.audit(u.company_id, "sso_configured", u.user_id, None, None, before, cfg)
    return cfg


# ---------- sign-in flow ----------
async def _company_for_email(email: str) -> Optional[dict]:
    dom = email.strip().lower().rsplit("@", 1)[-1]
    return await db.companies.find_one({"sso.provider": {"$ne": None}, "sso.domains": dom}, {"_id": 0})


@api.get("/sso/discover")
async def discover(email: str):
    """Login page asks: does this email's company use SSO? (Says only yes/no and the provider.)"""
    c = await _company_for_email(email) if "@" in email else None
    if not c or c["sso"]["provider"] not in available():
        return {"sso": False}
    return {"sso": True, "provider": c["sso"]["provider"], "required": bool(c["sso"].get("enforce"))}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


@api.get("/sso/start")
async def start(email: str):
    c = await _company_for_email(email) if "@" in email else None
    if not c or c["sso"]["provider"] not in available():
        raise HTTPException(404, "Single sign-on isn't set up for this email")
    provider = c["sso"]["provider"]
    p = PROVIDERS[provider]
    client_id, _ = _creds(provider)
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    await db.sso_states.insert_one({"state": state, "nonce": nonce, "verifier": verifier, "company_id": c["id"],
                                    "provider": provider, "login_hint": email.strip().lower(),
                                    "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=STATE_MINUTES)).isoformat()})
    params = {"client_id": client_id, "response_type": "code", "redirect_uri": _redirect_uri(provider),
              "scope": "openid email profile", "state": state, "nonce": nonce, "login_hint": email.strip(),
              "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"}
    if provider == "google":
        params["hd"] = c["sso"]["domains"][0] if len(c["sso"]["domains"]) == 1 else "*"
        params["prompt"] = "select_account"
    url = p["auth"].format(tenant=c["sso"].get("tenant_id") or "organizations") + "?" + urlencode(params)
    return {"url": url}


async def _exchange(provider: str, tenant: Optional[str], code: str, verifier: str) -> dict:
    client_id, secret = _creds(provider)
    try:
        async with httpx.AsyncClient(timeout=15) as cl:
            r = await cl.post(PROVIDERS[provider]["token"].format(tenant=tenant or "organizations"),
                              data={"grant_type": "authorization_code", "code": code, "redirect_uri": _redirect_uri(provider),
                                    "client_id": client_id, "client_secret": secret, "code_verifier": verifier})
    except httpx.HTTPError:
        raise HTTPException(502, "Couldn't reach the sign-in provider")
    if r.status_code != 200 or "id_token" not in r.json():
        raise HTTPException(401, "The sign-in provider refused the login")
    return r.json()


def _claims(provider: str, id_token: str, tenant: Optional[str], nonce: str) -> dict:
    client_id, _ = _creds(provider)
    try:
        # Received directly from the token endpoint over TLS: signature check is optional per OIDC Core 3.1.3.7,
        # the remaining claims are verified here.
        claims = jwt.decode(id_token, options={"verify_signature": False, "verify_aud": False, "verify_exp": False})
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid ID token")
    issuers = {i.format(tenant=tenant) for i in PROVIDERS[provider]["issuers"]}
    aud = claims.get("aud")
    if claims.get("iss") not in issuers or (aud != client_id and client_id not in (aud or [])):
        raise HTTPException(401, "ID token is for another app")
    if int(claims.get("exp", 0)) < datetime.now(timezone.utc).timestamp() or claims.get("nonce") != nonce:
        raise HTTPException(401, "ID token expired or replayed")
    return claims


def _email_from(provider: str, claims: dict, company: dict) -> str:
    cfg = company["sso"]
    if provider == "google":
        if (claims.get("hd") or "").lower() not in cfg["domains"] or not claims.get("email_verified"):
            raise HTTPException(403, "Sign in with your company Google Workspace account")
        email = claims.get("email") or ""
    else:
        if (claims.get("tid") or "").lower() != cfg.get("tenant_id"):
            raise HTTPException(403, "Sign in with your company Microsoft account")
        email = claims.get("email") or claims.get("preferred_username") or ""
    email = email.strip().lower()
    if email.rsplit("@", 1)[-1] not in cfg["domains"]:
        raise HTTPException(403, "That account's email isn't on your company's domain")
    return email


def _back(fragment: dict) -> RedirectResponse:
    return RedirectResponse(f"{_frontend()}/sso#{urlencode(fragment)}", status_code=302)


@api.get("/sso/callback/{provider}")
async def callback(provider: str, state: str = "", code: str = "", error: str = ""):
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown provider")
    st = await db.sso_states.find_one_and_delete({"state": state}) if state else None  # one use only
    if not st or st["provider"] != provider or st["expires_at"] < datetime.now(timezone.utc).isoformat():
        return _back({"error": "Your sign-in took too long or was already used. Please try again."})
    if error or not code:
        return _back({"error": "Sign-in was cancelled."})
    company = await db.companies.find_one({"id": st["company_id"]}, {"_id": 0})
    try:
        tokens = await _exchange(provider, (company.get("sso") or {}).get("tenant_id"), code, st["verifier"])
        claims = _claims(provider, tokens["id_token"], (company.get("sso") or {}).get("tenant_id"), st["nonce"])
        email = _email_from(provider, claims, company)
    except HTTPException as e:
        log.info(f"SSO refused for company {st['company_id']}: {e.detail}")
        return _back({"error": str(e.detail)})
    user = await db.users.find_one({**core.email_query(email), "company_id": company["id"], "active": True},
                                   {"_id": 0, "password_hash": 0})
    if not user:
        return _back({"error": "You don't have an account in this workspace yet — ask HR to add you."})
    await core.audit(company["id"], "sso_login", user["id"], user["id"], None, None, {"provider": provider})
    return _back({"token": core.make_token(user)})


async def _enforce(user: dict):
    """PASSWORD_LOGIN_HOOKS: when the company requires SSO, only Super Admins may still use a password."""
    if user.get("role") == "super_admin":
        return
    c = await core.get_company(user["company_id"])
    sso = (c or {}).get("sso") or {}
    if sso.get("enforce") and sso.get("provider") in available():
        raise HTTPException(403, f"Your company signs in with {sso['provider'].title()} — use “Sign in with SSO”")


core.PASSWORD_LOGIN_HOOKS.append(_enforce)


async def _ensure_indexes():
    await db.sso_states.create_index("state", unique=True)
    await db.companies.create_index("sso.domains", sparse=True)


core.STARTUP_HOOKS.append(_ensure_indexes)
