"""Shared building blocks: API router, roles, request models, auth, scoping, rate limiting, audit, notifications, extension hooks."""
import re, uuid, bcrypt, jwt, time
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta, date
from plans import PLANS, plan_of, has_feature, seat_limit
import base64
from worklog.config import JWT_SECRET, PUBLIC_BASE_URL
from worklog.database import db

api = APIRouter(prefix="/api")

security = HTTPBearer(auto_error=False)

# ---------- ROLES ----------
ROLES = ["super_admin", "hr", "supervisor", "developer", "team_member", "employee"]
ROLE_RANK = {r: i for i, r in enumerate(ROLES)}  # lower index = higher authority

TASK_STATUSES = ("todo", "in_progress", "done", "blocked")
PRIORITIES = ("low", "medium", "high", "critical")
MIN_PASSWORD_LEN = 8

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def today_utc() -> date:
    """All 'today' bookkeeping (daily updates, streaks, leave) uses the UTC calendar day."""
    return datetime.now(timezone.utc).date()

def norm_email(e: str) -> str:
    return (e or "").strip().lower()

def email_query(e: str) -> dict:
    """Case-insensitive exact email match (older rows may have been stored with mixed case)."""
    return {"email": {"$regex": f"^{re.escape(norm_email(e))}$", "$options": "i"}}

def check_password_strength(pw: str):
    if len(pw or "") < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters")

def gen_id() -> str:
    return str(uuid.uuid4())

# ---------- PYDANTIC MODELS ----------
class TokenUser(BaseModel):
    user_id: str
    company_id: str
    role: str
    team_id: Optional[str] = None
    supervisor_id: Optional[str] = None
    name: str
    email: str

class RegisterCompanyIn(BaseModel):
    company_name: str
    admin_name: str
    admin_email: EmailStr
    admin_password: str
    plan: str = "team"  # solo | team | business | enterprise
    accepted_terms: bool = False

class LoginIn(BaseModel):
    email: EmailStr
    password: str

class CreateUserIn(BaseModel):
    name: str
    email: EmailStr
    password: str
    role: str
    team_id: Optional[str] = None
    supervisor_id: Optional[str] = None
    timezone: str = "UTC"
    language: str = "en"
    telegram_id: Optional[str] = None

class CreateTeamIn(BaseModel):
    name: str
    supervisor_id: Optional[str] = None

class TaskIn(BaseModel):
    title: str
    description: str = ""
    assigned_to_user_id: str
    type: str = "general"  # technical/operational/hr/general
    priority: str = "medium"  # low/medium/high/critical
    due_date: Optional[str] = None
    is_recurring: bool = False
    recurrence_rule: Optional[str] = None
    is_shared: bool = False
    shared_with_user_ids: List[str] = []

class TaskUpdateIn(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None  # todo/in_progress/done/blocked
    due_date: Optional[str] = None
    blocker_text: Optional[str] = None

class PriorityChangeIn(BaseModel):
    new_priority: str
    reason: str
    requires_sacrifice: bool = False
    sacrificed_task_ids: List[str] = []

class DailyUpdateIn(BaseModel):
    raw_message: str
    client_id: Optional[str] = None   # device-generated id (offline sync): the same update is never applied twice
    date: Optional[str] = None        # day it was written (offline sync), today or up to 3 days back
    completed_task_ids: List[str] = []
    in_progress_task_ids: List[str] = []
    blocker_text: Optional[str] = None
    mood_score: Optional[int] = None  # 1-5
    answers: Dict[str, str] = {}      # replies to the company's daily-update template (roadmap 3.5)

class LeaveIn(BaseModel):
    start_date: str
    end_date: str
    leave_type: str = "annual"
    reason: Optional[str] = None

class LeaveApproveIn(BaseModel):
    approved: bool
    note: Optional[str] = None

class ArchiveIn(BaseModel):
    reason: str

# ---------- AUTH HELPERS ----------
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()

def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except Exception:
        return False

def make_token(u: dict) -> str:
    payload = {
        "user_id": u["id"],
        "company_id": u["company_id"],
        "role": u["role"],
        "team_id": u.get("team_id"),
        "supervisor_id": u.get("supervisor_id"),
        "name": u["name"],
        "email": u["email"],
        "tv": int(u.get("token_version", 0)),
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

async def user_from_token(token: str) -> TokenUser:
    """Decode a JWT and re-load the user from the DB, so deactivation, role changes and
    password/email changes (token_version bump) take effect immediately."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token")
    user = await db.users.find_one({"id": payload.get("user_id"), "company_id": payload.get("company_id")},
                                   {"_id": 0, "password_hash": 0})
    if not user or not user.get("active", True):
        raise HTTPException(401, "Account not found or deactivated")
    if int(user.get("token_version", 0)) != int(payload.get("tv", 0)):
        raise HTTPException(401, "Session expired — please sign in again")
    return TokenUser(user_id=user["id"], company_id=user["company_id"], role=user["role"],
                     team_id=user.get("team_id"), supervisor_id=user.get("supervisor_id"),
                     name=user["name"], email=user["email"])

async def current_user(creds: HTTPAuthorizationCredentials = Depends(security)) -> TokenUser:
    if not creds:
        raise HTTPException(401, "Missing token")
    return await user_from_token(creds.credentials)

def require_roles(*roles: str):
    def dep(u: TokenUser = Depends(current_user)) -> TokenUser:
        if u.role not in roles:
            raise HTTPException(403, f"Role {u.role} not allowed; needs one of {roles}")
        return u
    return dep

# ---------- EXTENSION HOOKS (filled by advanced.py) ----------
# async fn(task_before: dict, updates: dict, actor: TokenUser) — called after a task is updated
TASK_UPDATE_HOOKS: List[Any] = []
async def brand_of(company_id: str, with_logo: bool = False) -> Dict[str, Any]:
    """The company's branding for reports and messages (roadmap 3.6); the product's own when not switched on."""
    c = await db.companies.find_one({"id": company_id}, {"_id": 0}) or {}
    b = c.get("branding") or {}
    own = has_feature(c, "branding") and any(b.get(k) for k in ("app_name", "primary_color", "logo"))
    if c.get("partner_id") and not own:
        # a white-label partner's client shows the partner's product (roadmap 4.2)
        if await db.companies.find_one({"id": c["partner_id"], "partner.enabled": True}, {"_id": 1}):
            return await brand_of(c["partner_id"], with_logo)
    if not has_feature(c, "branding"):
        return {"enabled": False, "name": c.get("name", ""), "primary_color": None, "logo_url": None, "email_from_name": None}
    out = {"enabled": True, "name": b.get("app_name") or c.get("name", ""), "primary_color": b.get("primary_color"),
           "email_from_name": b.get("email_from_name") or b.get("app_name") or c.get("name", ""),
           "logo_url": f"{PUBLIC_BASE_URL}/api/public/branding/{company_id}/logo?v={b['logo']['version']}"
           if b.get("logo") and PUBLIC_BASE_URL else None}
    if with_logo and b.get("logo"):
        out["logo_bytes"] = base64.b64decode(b["logo"]["data"])
    return out

# async fn(user_doc: dict) — runs after a correct password, may refuse password sign-in (sso.py enforces SSO)
PASSWORD_LOGIN_HOOKS: List[Any] = []
# async fn(leave_doc: dict, actor: TokenUser) -> Optional[dict] — validate / enrich a leave request before it is
# saved (may raise HTTPException); returned dicts are merged into the document (leave_policies.py)
LEAVE_REQUEST_HOOKS: List[Any] = []
# async fn() — run once at startup (indexes for extension modules)
STARTUP_HOOKS: List[Any] = []
# async fn(user_doc: dict, text: str) -> Optional[str] — first non-None reply wins
TELEGRAM_COMMAND_HOOKS: List[Any] = []
# (async job, APScheduler CronTrigger kwargs, job id) — added to the scheduler when SCHEDULER_ENABLED
SCHEDULED_JOBS: List[Any] = []

async def get_company(company_id: str) -> dict:
    return await db.companies.find_one({"id": company_id}, {"_id": 0}) or {}

async def enforce_seat_limit(company_id: str, adding: int = 1):
    company = await get_company(company_id)
    limit = seat_limit(company)
    if limit is None:
        return
    active = await db.users.count_documents({"company_id": company_id, "active": True})
    if active + adding > limit:
        bought = (company.get("billing") or {}).get("seats")
        if bought and limit == bought:
            raise HTTPException(402, f"Your subscription covers {limit} seat(s). Add seats in Workspace → Billing to invite more people.")
        raise HTTPException(402, f"Your {PLANS[plan_of(company)]['label']} plan allows {limit} user(s). Upgrade the plan to add more people.")

def require_feature(feature: str):
    async def dep(u: TokenUser = Depends(current_user)) -> TokenUser:
        if not has_feature(await get_company(u.company_id), feature):
            raise HTTPException(402, f"'{feature}' is not included in your plan. Upgrade in Workspace settings.")
        return u
    return dep

# ---------- SCOPING HELPERS ----------
async def supervised_ids(u: TokenUser) -> List[str]:
    """IDs of users who report directly to this supervisor (same company)."""
    rows = await db.users.find({"company_id": u.company_id, "supervisor_id": u.user_id}, {"_id": 0, "id": 1}).to_list(5000)
    return [r["id"] for r in rows]

async def can_view_task(u: TokenUser, t: dict) -> bool:
    if u.role in ("super_admin", "hr"):
        return True
    if t.get("assigned_to_user_id") == u.user_id or u.user_id in (t.get("shared_with_user_ids") or []):
        return True
    if u.role == "supervisor":
        return t.get("assigned_to_user_id") in await supervised_ids(u)
    if u.role == "developer":
        return t.get("type") == "technical" and t.get("team_id") == u.team_id
    if u.role == "team_member":
        return bool(t.get("is_shared")) and t.get("team_id") == u.team_id
    return False

async def can_manage_task(u: TokenUser, t: dict) -> bool:
    """Manager-level control (edit any field, re-prioritise, archive)."""
    if u.role in ("super_admin", "hr"):
        return True
    if u.role == "supervisor":
        return t.get("assigned_to_user_id") == u.user_id or t.get("assigned_to_user_id") in await supervised_ids(u)
    if u.role == "developer":
        return t.get("type") == "technical" and (t.get("team_id") == u.team_id or t.get("assigned_to_user_id") == u.user_id)
    return False

async def validate_org_refs(company_id: str, team_id: Optional[str], supervisor_id: Optional[str]):
    if team_id and not await db.teams.find_one({"id": team_id, "company_id": company_id}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "team_id does not belong to this company")
    if supervisor_id:
        sup = await db.users.find_one({"id": supervisor_id, "company_id": company_id}, {"_id": 0, "role": 1})
        if not sup or sup.get("role") not in ("supervisor", "hr", "super_admin"):
            raise HTTPException(400, "supervisor_id must be a supervisor/HR/admin in this company")

# ---------- LOGIN RATE LIMIT (in-process; use a shared store if running several workers) ----------
_LOGIN_FAILS: Dict[str, List[float]] = {}
LOGIN_MAX_FAILS, LOGIN_WINDOW_S = 10, 15 * 60

def _login_key(email: str, ip: str) -> str:
    return f"{norm_email(email)}|{ip}"

def check_login_rate(key: str):
    cutoff = time.time() - LOGIN_WINDOW_S
    fails = [t for t in _LOGIN_FAILS.get(key, []) if t > cutoff]
    _LOGIN_FAILS[key] = fails
    if len(fails) >= LOGIN_MAX_FAILS:
        raise HTTPException(429, "Too many failed sign-in attempts. Try again in 15 minutes.")

# ---------- AUDIT + NOTIFICATIONS ----------
async def audit(company_id: str, action: str, by_user: str, target_user: Optional[str], task_id: Optional[str], old: Any, new: Any, reason: Optional[str] = None):
    def _clean(v):
        if isinstance(v, dict):
            return {k: _clean(x) for k, x in v.items() if k != "_id"}
        if isinstance(v, list):
            return [_clean(x) for x in v]
        return v
    await db.audit_log.insert_one({
        "id": gen_id(),
        "company_id": company_id,
        "action_type": action,
        "performed_by_user_id": by_user,
        "target_user_id": target_user,
        "task_id": task_id,
        "old_value": _clean(old),
        "new_value": _clean(new),
        "reason": reason,
        "timestamp": now_iso(),
    })

async def notify(company_id: str, user_id: str, type_: str, message: str, related_task_id: Optional[str] = None):
    await db.notifications.insert_one({
        "id": gen_id(),
        "company_id": company_id,
        "user_id": user_id,
        "type": type_,
        "message": message,
        "read": False,
        "related_task_id": related_task_id,
        "created_at": now_iso(),
    })
