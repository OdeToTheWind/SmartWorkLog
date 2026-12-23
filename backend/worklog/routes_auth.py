"""Health, sign-up, sign-in, profile, password and email changes."""
import os, json, asyncio, time
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr
from typing import Dict, Any
from plans import PLANS, DEFAULT_SETTINGS, billing_enabled
from worklog.config import GEMINI_API_KEY
from worklog.database import db
from worklog.common import PASSWORD_LOGIN_HOOKS, LoginIn, RegisterCompanyIn, TokenUser, _LOGIN_FAILS, _login_key, api, audit, check_login_rate, check_password_strength, current_user, email_query, gen_id, hash_password, make_token, norm_email, now_iso, verify_password

# ---------- ROUTES: AUTH ----------
APP_VERSION = os.environ.get("APP_VERSION", "2.0.0")
_STARTED_AT = time.time()

@api.get("/")
async def root():
    return {"app": "Smart WorkLog AI", "ok": True}

@api.get("/health")
async def health():
    """For uptime monitors (UptimeRobot, Better Stack, Railway health checks): 200 when the database answers, else 503."""
    checks: Dict[str, Any] = {}
    try:
        await asyncio.wait_for(db.command("ping"), timeout=3)
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "down"
    import storage as _st
    checks["storage"] = _st.backend() or "not configured"
    checks["ai"] = "gemini" if GEMINI_API_KEY else "rules"
    ok = checks["database"] == "ok"
    body = {"ok": ok, "version": APP_VERSION, "uptime_s": int(time.time() - _STARTED_AT), "checks": checks}
    return Response(content=json.dumps(body), status_code=200 if ok else 503, media_type="application/json")

@api.post("/auth/register-company")
async def register_company(body: RegisterCompanyIn):
    check_password_strength(body.admin_password)
    if not body.company_name.strip() or not body.admin_name.strip():
        raise HTTPException(400, "Company name and admin name are required")
    body.admin_email = norm_email(body.admin_email)
    if body.plan not in PLANS:
        raise HTTPException(400, f"Unknown plan; use one of {list(PLANS)}")
    if os.environ.get("SINGLE_COMPANY", "").lower() == "true" and await db.companies.find_one({}, {"_id": 1}):
        # dedicated / on-premise install (roadmap 4.3): one workspace, created at install time
        raise HTTPException(403, "This server hosts a single workspace — ask your administrator for an account")
    if billing_enabled() and not PLANS[body.plan]["self_serve"]:
        raise HTTPException(400, f"{PLANS[body.plan]['label']} is set up with our team — start a Business trial or contact sales.")
    existing = await db.users.find_one(email_query(body.admin_email), {"_id": 0, "id": 1})
    if existing:
        raise HTTPException(400, "Email already exists")
    company_id = gen_id()
    user_id = gen_id()
    await db.companies.insert_one({
        "id": company_id, "name": body.company_name, "created_at": now_iso(),
        "working_days": ["mon","tue","wed","thu","fri"], "retention_months": 12,
        "plan": body.plan, "settings": dict(DEFAULT_SETTINGS),
        "terms_accepted_at": now_iso() if body.accepted_terms else None,
    })
    user = {
        "id": user_id, "company_id": company_id, "name": body.admin_name, "email": body.admin_email,
        "password_hash": hash_password(body.admin_password), "role": "super_admin",
        "team_id": None, "supervisor_id": None, "timezone": "UTC", "language": "en",
        "telegram_id": None, "profile_photo_url": None, "streak_count": 0,
        "notification_prefs": {"quiet_hours": None, "do_not_disturb": False},
        "badges": [], "created_at": now_iso(), "active": True,
    }
    await db.users.insert_one(user)
    # also create HR account by default? No, super admin can create.
    token = make_token(user)
    user.pop("password_hash", None)
    return {"token": token, "user": {k: v for k, v in user.items() if k != "_id"}}

@api.post("/auth/login")
async def login(body: LoginIn, request: Request):
    key = _login_key(body.email, request.client.host if request.client else "?")
    check_login_rate(key)
    u = await db.users.find_one({**email_query(body.email), "active": True}, {"_id": 0})
    if not u or not verify_password(body.password, u["password_hash"]):
        _LOGIN_FAILS.setdefault(key, []).append(time.time())
        raise HTTPException(401, "Invalid credentials")
    _LOGIN_FAILS.pop(key, None)
    for hook in PASSWORD_LOGIN_HOOKS:
        await hook(u)
    token = make_token(u)
    u.pop("password_hash", None)
    return {"token": token, "user": u}

@api.get("/auth/me")
async def me(u: TokenUser = Depends(current_user)):
    user = await db.users.find_one({"id": u.user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(404, "User not found")
    return user

class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str

@api.post("/auth/change-password")
async def change_password(body: ChangePasswordIn, u: TokenUser = Depends(current_user)):
    check_password_strength(body.new_password)
    if body.current_password == body.new_password:
        raise HTTPException(400, "New password must be different from current password")
    user = await db.users.find_one({"id": u.user_id, "active": True}, {"_id": 0})
    if not user:
        raise HTTPException(404, "User not found")
    if not verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(401, "Current password is incorrect")
    # Bumping token_version signs out every other session that used the old password.
    await db.users.update_one({"id": u.user_id}, {"$set": {"password_hash": hash_password(body.new_password), "must_change_password": False},
                                                  "$inc": {"token_version": 1}})
    await audit(u.company_id, "password_changed", u.user_id, u.user_id, None, None, {"self": True})
    user["token_version"] = int(user.get("token_version", 0)) + 1
    return {"ok": True, "token": make_token(user)}

class ChangeEmailIn(BaseModel):
    current_password: str
    new_email: EmailStr

@api.post("/auth/change-email")
async def change_email(body: ChangeEmailIn, u: TokenUser = Depends(current_user)):
    new_email = body.new_email.lower().strip()
    user = await db.users.find_one({"id": u.user_id, "active": True}, {"_id": 0})
    if not user:
        raise HTTPException(404, "User not found")
    if not verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(401, "Password is incorrect")
    if new_email == user["email"].lower():
        raise HTTPException(400, "New email must be different from current email")
    clash = await db.users.find_one({**email_query(new_email), "id": {"$ne": u.user_id}}, {"_id": 0, "id": 1})
    if clash:
        raise HTTPException(400, "Email already in use by another account")
    old_email = user["email"]
    await db.users.update_one({"id": u.user_id}, {"$set": {"email": new_email}, "$inc": {"token_version": 1}})
    await audit(u.company_id, "email_changed", u.user_id, u.user_id, None, {"email": old_email}, {"email": new_email})
    # Re-issue token with new email so the UI doesn't get logged out (other sessions are revoked)
    user["email"] = new_email
    user["token_version"] = int(user.get("token_version", 0)) + 1
    token = make_token(user)
    user.pop("password_hash", None)
    return {"ok": True, "token": token, "user": {k: v for k, v in user.items() if k != "_id"}}
