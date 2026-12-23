"""Smart WorkLog AI - FastAPI Backend
Multi-tenant workforce management. JWT auth. Priority escalation. Audit log. AI daily-update parsing via Gemini 2.5 Flash.
"""
from fastapi import FastAPI, APIRouter, Depends, HTTPException, Request, UploadFile, File, Query, Header, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta, date
from pathlib import Path
from contextlib import asynccontextmanager
from plans import PLANS, DEFAULT_SETTINGS, plan_of, has_feature, seat_limit, billing_enabled
import os, re, uuid, logging, bcrypt, jwt, json, asyncio, io, requests, hmac, hashlib, time

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

MONGO_URL = os.environ['MONGO_URL']
DB_NAME = os.environ['DB_NAME']
JWT_SECRET = os.environ['JWT_SECRET']
# These values were once committed to a public repository and must never be used again.
_LEAKED_JWT_SECRETS = {"smart-worklog-ai-secret-change-in-prod-9f8a7b6c5d4e3f2a1"}
if JWT_SECRET in _LEAKED_JWT_SECRETS or len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET is leaked or too short (min 32 chars). Generate one with: openssl rand -hex 32")
EMERGENT_LLM_KEY = os.environ.get('EMERGENT_LLM_KEY', '')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')  # MOCKED if empty
# Secret Telegram echoes back in X-Telegram-Bot-Api-Secret-Token. Derived from the bot token when not set explicitly.
TELEGRAM_WEBHOOK_SECRET = os.environ.get('TELEGRAM_WEBHOOK_SECRET') or (
    hashlib.sha256(f"tg-webhook:{TELEGRAM_BOT_TOKEN}".encode()).hexdigest() if TELEGRAM_BOT_TOKEN else "")
MAKE_WEBHOOK_SECRET = os.environ.get('MAKE_WEBHOOK_SECRET', '')  # cron endpoints are disabled when empty
MAKE_DIGEST_WEBHOOK_URL = os.environ.get('MAKE_DIGEST_WEBHOOK_URL', '')
MAKE_WEEKLY_PDF_WEBHOOK_URL = os.environ.get('MAKE_WEEKLY_PDF_WEBHOOK_URL', '')
SCHEDULER_ENABLED = os.environ.get('SCHEDULER_ENABLED', 'false').lower() == 'true'
DIGEST_HOUR_UTC = int(os.environ.get('DIGEST_HOUR_UTC', '18'))
PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', '')
APP_NAME = "smart-worklog-ai"

client = AsyncIOMotorClient(MONGO_URL)
db = client[DB_NAME]

@asynccontextmanager
async def lifespan(_app):
    await _startup()  # defined near the bottom of this module
    yield
    client.close()

app = FastAPI(title="Smart WorkLog AI", lifespan=lifespan)
api = APIRouter(prefix="/api")
security = HTTPBearer(auto_error=False)

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger("worklog")

SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN:  # optional error tracking: pip install sentry-sdk, set SENTRY_DSN
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=SENTRY_DSN, traces_sample_rate=float(os.environ.get("SENTRY_TRACES_RATE", "0")),
                        send_default_pii=False, environment=os.environ.get("APP_ENV", "production"))
        log.info("Sentry error tracking enabled")
    except ImportError:
        log.warning("SENTRY_DSN is set but sentry-sdk is not installed")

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
    completed_task_ids: List[str] = []
    in_progress_task_ids: List[str] = []
    blocker_text: Optional[str] = None
    mood_score: Optional[int] = None  # 1-5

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

# ---------- AI (Gemini 2.5 Flash — direct Google API via google-genai SDK) ----------
_gemini_client = None
def _ensure_gemini():
    global _gemini_client
    if _gemini_client is not None:
        return True
    if not GEMINI_API_KEY:
        return False
    try:
        from google import genai as _genai_pkg
        _gemini_client = _genai_pkg.Client(api_key=GEMINI_API_KEY)
        return True
    except Exception as e:
        log.warning(f"Gemini client init failed: {e}")
        return False

def _gemini_call(system: str, prompt: str) -> Optional[str]:
    """Synchronous Gemini call wrapped so callers can await via asyncio.to_thread."""
    if not _ensure_gemini():
        return None
    try:
        from google.genai import types as _genai_types
        resp = _gemini_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=_genai_types.GenerateContentConfig(system_instruction=system),
        )
        return (resp.text or "").strip()
    except Exception as e:
        log.warning(f"Gemini call failed: {e}")
        return None

async def ai_parse_update(raw_message: str, known_tasks: List[dict]) -> dict:
    """Parse a daily-update text. Returns mood_score/urgency/summary/ai_reply/language."""
    task_list_str = "\n".join([f"- {t['id']}: {t['title']}" for t in known_tasks[:30]])
    system = (
        "You are a workforce assistant. Parse an employee's daily update message and return strict JSON with keys: "
        "mood_score (int 1-5), urgency (low|medium|high), summary (one sentence), ai_reply (warm 2-sentence reply in user's language), "
        "language (ISO code: en/hi/ar/ur/bn/fr/sw). Reply ONLY with JSON, no markdown."
    )
    prompt = f"Known tasks:\n{task_list_str}\n\nEmployee message:\n{raw_message}\n\nReturn JSON only."
    text = await asyncio.to_thread(_gemini_call, system, prompt)
    if not text:
        return {"mood_score": 3, "urgency": "low", "summary": raw_message[:140], "ai_reply": "Update logged.", "language": "en"}
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 2:
            text = parts[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
    try:
        data = json.loads(text)
        return {
            "mood_score": int(data.get("mood_score", 3)),
            "urgency": data.get("urgency", "low"),
            "summary": data.get("summary", raw_message[:140]),
            "ai_reply": data.get("ai_reply", "Update logged."),
            "language": data.get("language", "en"),
        }
    except Exception as e:
        log.warning(f"AI parse JSON decode failed: {e}; raw='{text[:200]}'")
        return {"mood_score": 3, "urgency": "low", "summary": raw_message[:140], "ai_reply": "Update logged.", "language": "en"}

async def ai_digest(company_id: str) -> str:
    today = today_utc().isoformat()
    updates = await db.daily_updates.find({"company_id": company_id, "date": today}, {"_id": 0}).to_list(500)
    tasks_open = await db.tasks.count_documents({"company_id": company_id, "status": {"$ne": "done"}, "archived": {"$ne": True}})
    crit = await db.tasks.count_documents({"company_id": company_id, "priority": "critical", "status": {"$ne": "done"}, "archived": {"$ne": True}})
    avg_mood = sum([u.get("mood_score", 3) for u in updates]) / len(updates) if updates else 0
    raw_summary = f"Updates today: {len(updates)} | Avg mood: {avg_mood:.1f}/5 | Open tasks: {tasks_open} | Critical: {crit}"
    text = await asyncio.to_thread(
        _gemini_call,
        "You are an HR assistant. Write a friendly, plain-English 3-sentence digest based on today's workforce stats. No data dump.",
        raw_summary,
    )
    return text or raw_summary

async def tg_translate_reply(text: str, lang: str) -> str:
    if lang in ("en", "", None):
        return text
    out = await asyncio.to_thread(
        _gemini_call,
        f"Translate the user's text naturally into language code '{lang}'. Reply ONLY with the translation.",
        text,
    )
    return out or text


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
    await db.users.update_one({"id": u.user_id}, {"$set": {"password_hash": hash_password(body.new_password)},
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

# ---------- ROUTES: USERS / TEAMS ----------
class UserProfileIn(BaseModel):
    name: Optional[str] = None
    timezone: Optional[str] = None
    language: Optional[str] = None
    notification_prefs: Optional[Dict[str, Any]] = None
    # Telegram identity is set only through POST /telegram/link (which enforces uniqueness).

@api.patch("/users/me")
async def update_my_profile(body: UserProfileIn, u: TokenUser = Depends(current_user)):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        return {"ok": True}
    await db.users.update_one({"id": u.user_id}, {"$set": updates})
    return {"ok": True, "updated": updates}

class AdminUserPatch(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    team_id: Optional[str] = None  # "" to clear
    supervisor_id: Optional[str] = None  # "" to clear
    timezone: Optional[str] = None
    language: Optional[str] = None
    telegram_username: Optional[str] = None
    active: Optional[bool] = None

@api.patch("/users/{user_id}")
async def admin_update_user(user_id: str, body: AdminUserPatch, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    target = await db.users.find_one({"id": user_id, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not target:
        raise HTTPException(404, "User not found")
    if u.role == "hr" and target.get("role") == "super_admin":
        raise HTTPException(403, "HR cannot modify super_admin")
    updates: Dict[str, Any] = {}
    raw = body.model_dump()
    for k, v in raw.items():
        if v is None: continue
        if k in ("team_id", "supervisor_id") and v == "":
            updates[k] = None
        elif k == "role" and v not in ROLES:
            raise HTTPException(400, f"Invalid role {v}")
        else:
            updates[k] = v
    if updates.get("role") == "super_admin" and u.role != "super_admin":
        raise HTTPException(403, "Only a Super Admin can grant the super_admin role")
    if user_id == u.user_id and ("role" in updates or updates.get("active") is False):
        raise HTTPException(400, "You cannot change your own role or deactivate yourself")
    if updates.get("supervisor_id") == user_id:
        raise HTTPException(400, "A user cannot supervise themselves")
    await validate_org_refs(u.company_id, updates.get("team_id"), updates.get("supervisor_id"))
    if updates.get("active") is True and not target.get("active", True):
        await enforce_seat_limit(u.company_id)
    if updates:
        await db.users.update_one({"id": user_id}, {"$set": updates})
        await audit(u.company_id, "user_updated", u.user_id, user_id, None,
                    {k: target.get(k) for k in updates.keys()}, updates)
    new_doc = await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})
    return new_doc

class TeamPatchIn(BaseModel):
    name: Optional[str] = None
    supervisor_id: Optional[str] = None  # "" to clear

@api.patch("/teams/{team_id}")
async def update_team(team_id: str, body: TeamPatchIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    team = await db.teams.find_one({"id": team_id, "company_id": u.company_id}, {"_id": 0})
    if not team:
        raise HTTPException(404, "Team not found")
    updates: Dict[str, Any] = {}
    if body.name is not None: updates["name"] = body.name
    if body.supervisor_id is not None:
        updates["supervisor_id"] = None if body.supervisor_id == "" else body.supervisor_id
    await validate_org_refs(u.company_id, None, updates.get("supervisor_id"))
    if updates:
        await db.teams.update_one({"id": team_id}, {"$set": updates})
        await audit(u.company_id, "team_updated", u.user_id, None, None,
                    {k: team.get(k) for k in updates.keys()}, updates)
    return await db.teams.find_one({"id": team_id}, {"_id": 0})

@api.delete("/teams/{team_id}")
async def delete_team(team_id: str, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    team = await db.teams.find_one({"id": team_id, "company_id": u.company_id}, {"_id": 0})
    if not team:
        raise HTTPException(404, "Team not found")
    # Unset team_id on any members
    moved = await db.users.update_many({"company_id": u.company_id, "team_id": team_id}, {"$set": {"team_id": None}})
    await db.teams.delete_one({"id": team_id})
    await audit(u.company_id, "team_deleted", u.user_id, None, None, team, None)
    return {"ok": True, "members_unassigned": moved.modified_count}

@api.post("/users")
async def create_user(body: CreateUserIn, u: TokenUser = Depends(current_user)):
    if u.role not in ("super_admin", "hr"):
        raise HTTPException(403, "Only Super Admin / HR can create users")
    if body.role not in ROLES:
        raise HTTPException(400, "Invalid role")
    if u.role == "hr" and body.role in ("super_admin",):
        raise HTTPException(403, "HR cannot create super_admin")
    check_password_strength(body.password)
    body.email = norm_email(body.email)
    existing = await db.users.find_one(email_query(body.email), {"_id": 0, "id": 1})
    if existing:
        raise HTTPException(400, "Email already exists")
    await validate_org_refs(u.company_id, body.team_id, body.supervisor_id)
    await enforce_seat_limit(u.company_id)
    if body.telegram_id and await db.users.find_one({"$or": [{"telegram_id": body.telegram_id}, {"telegram_chat_id": body.telegram_id}]}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "That Telegram id is already linked to another account")
    user_id = gen_id()
    doc = {
        "id": user_id, "company_id": u.company_id, "name": body.name, "email": body.email,
        "password_hash": hash_password(body.password), "role": body.role,
        "team_id": body.team_id, "supervisor_id": body.supervisor_id,
        "timezone": body.timezone, "language": body.language, "telegram_id": body.telegram_id,
        "profile_photo_url": None, "streak_count": 0,
        "notification_prefs": {"quiet_hours": None, "do_not_disturb": False},
        "badges": [], "created_at": now_iso(), "active": True,
    }
    await db.users.insert_one(doc)
    await audit(u.company_id, "user_created", u.user_id, user_id, None, None, {"role": body.role, "email": body.email})
    doc.pop("password_hash", None)
    doc.pop("_id", None)
    return doc

class BulkUserRowIn(BaseModel):
    name: str
    email: EmailStr
    password: Optional[str] = None
    role: str = "employee"
    team_name: Optional[str] = None
    supervisor_email: Optional[str] = None
    timezone: str = "UTC"
    language: str = "en"
    telegram_id: Optional[str] = None

class BulkUserImportIn(BaseModel):
    rows: List[BulkUserRowIn]
    create_missing_teams: bool = True

def _gen_default_password(name: str) -> str:
    # Random temp password (shown once to HR). Not derived from the user's name.
    import secrets
    return secrets.token_urlsafe(9)

@api.post("/users/bulk-import")
async def bulk_import_users(body: BulkUserImportIn, u: TokenUser = Depends(current_user)):
    if u.role not in ("super_admin", "hr"):
        raise HTTPException(403, "Only Super Admin / HR can bulk-import users")
    if not body.rows:
        raise HTTPException(400, "No rows to import")
    if len(body.rows) > 500:
        raise HTTPException(400, "Maximum 500 rows per import")
    company = await get_company(u.company_id)
    if not has_feature(company, "bulk_import"):
        raise HTTPException(402, "Bulk import is not included in your plan")
    seat_limit = PLANS[plan_of(company)]["max_users"]
    active_users = await db.users.count_documents({"company_id": u.company_id, "active": True})

    # Preload existing emails (case-insensitive) and teams scoped to this company
    existing_emails = {(d["email"] or "").lower() for d in await db.users.find({}, {"_id": 0, "email": 1}).to_list(50000)}
    teams = await db.teams.find({"company_id": u.company_id}, {"_id": 0}).to_list(2000)
    teams_by_name = {(t["name"] or "").strip().lower(): t for t in teams}
    company_users = await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "email": 1, "role": 1}).to_list(5000)
    users_by_email = {(usr["email"] or "").lower(): usr for usr in company_users}

    created, skipped, errors = [], [], []
    seen_in_batch = set()

    for idx, row in enumerate(body.rows):
        line = idx + 1
        try:
            email = (row.email or "").lower().strip()
            if not email or not row.name:
                errors.append({"row": line, "email": email, "error": "name and email are required"})
                continue
            if email in seen_in_batch:
                skipped.append({"row": line, "email": email, "reason": "duplicate in CSV"})
                continue
            seen_in_batch.add(email)
            if email in existing_emails:
                skipped.append({"row": line, "email": email, "reason": "email already exists"})
                continue
            if row.role not in ROLES:
                errors.append({"row": line, "email": email, "error": f"invalid role '{row.role}'"})
                continue
            if u.role == "hr" and row.role == "super_admin":
                errors.append({"row": line, "email": email, "error": "HR cannot create super_admin"})
                continue
            if row.password and len(row.password) < MIN_PASSWORD_LEN:
                errors.append({"row": line, "email": email, "error": f"password must be at least {MIN_PASSWORD_LEN} characters"})
                continue

            # Resolve team
            team_id = None
            if row.team_name:
                key = row.team_name.strip().lower()
                t = teams_by_name.get(key)
                if not t and body.create_missing_teams:
                    tid = gen_id()
                    new_team = {"id": tid, "company_id": u.company_id, "name": row.team_name.strip(), "supervisor_id": None, "created_at": now_iso()}
                    await db.teams.insert_one(new_team)
                    teams_by_name[key] = new_team
                    t = new_team
                if t:
                    team_id = t["id"]

            # Resolve supervisor by email
            supervisor_id = None
            if row.supervisor_email:
                sup_email = row.supervisor_email.lower().strip()
                sup = users_by_email.get(sup_email)
                if sup and sup.get("role") in ("supervisor", "hr", "super_admin"):
                    supervisor_id = sup["id"]
                elif sup_email:
                    errors.append({"row": line, "email": email, "error": f"supervisor '{sup_email}' not found or not a supervisor"})
                    continue

            if seat_limit is not None and active_users >= seat_limit:
                errors.append({"row": line, "email": email, "error": f"plan seat limit ({seat_limit}) reached"})
                continue
            password = row.password or _gen_default_password(row.name)
            user_id = gen_id()
            doc = {
                "id": user_id, "company_id": u.company_id, "name": row.name.strip(), "email": email,
                "password_hash": hash_password(password), "role": row.role,
                "team_id": team_id, "supervisor_id": supervisor_id,
                "timezone": row.timezone or "UTC", "language": row.language or "en",
                "telegram_id": row.telegram_id, "profile_photo_url": None, "streak_count": 0,
                "notification_prefs": {"quiet_hours": None, "do_not_disturb": False},
                "badges": [], "created_at": now_iso(), "active": True,
            }
            await db.users.insert_one(doc)
            existing_emails.add(email)
            active_users += 1
            users_by_email[email] = {"id": user_id, "email": email, "role": row.role}
            created.append({
                "row": line, "id": user_id, "email": email, "name": row.name.strip(),
                "role": row.role, "temp_password": password if not row.password else None,
            })
        except Exception as exc:
            errors.append({"row": line, "email": (row.email or ""), "error": str(exc)})

    await audit(u.company_id, "user_bulk_import", u.user_id, None, None, None,
                {"created": len(created), "skipped": len(skipped), "errors": len(errors)})
    return {
        "summary": {"total": len(body.rows), "created": len(created), "skipped": len(skipped), "errors": len(errors)},
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }

@api.get("/users")
async def list_users(u: TokenUser = Depends(current_user)):
    q = {"company_id": u.company_id}
    if u.role == "supervisor":
        q["$or"] = [{"supervisor_id": u.user_id}, {"id": u.user_id}]
    elif u.role in ("employee", "team_member", "developer"):
        # see teammates only
        if u.team_id:
            q["team_id"] = u.team_id
        else:
            q["id"] = u.user_id
    users = await db.users.find(q, {"_id": 0, "password_hash": 0}).to_list(2000)
    return users

@api.post("/teams")
async def create_team(body: CreateTeamIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    await validate_org_refs(u.company_id, None, body.supervisor_id)
    tid = gen_id()
    doc = {"id": tid, "company_id": u.company_id, "name": body.name, "supervisor_id": body.supervisor_id, "member_ids": [], "created_at": now_iso()}
    await db.teams.insert_one(doc)
    await audit(u.company_id, "team_created", u.user_id, None, None, None, {"team_id": tid, "name": body.name})
    doc.pop("_id", None)
    return doc

@api.get("/teams")
async def list_teams(u: TokenUser = Depends(current_user)):
    teams = await db.teams.find({"company_id": u.company_id}, {"_id": 0}).to_list(1000)
    return teams

# ---------- ROUTES: TASKS ----------
def can_create_task_for(role: str, target_role: str, is_shared: bool) -> bool:
    if role in ("super_admin", "hr"): return True
    if role == "supervisor": return True
    if role == "developer": return True
    if role == "team_member": return is_shared
    if role == "employee": return False  # only own; handled separately
    return False

@api.post("/tasks")
async def create_task(body: TaskIn, u: TokenUser = Depends(current_user)):
    # Role checks
    if u.role == "employee" and body.assigned_to_user_id != u.user_id:
        raise HTTPException(403, "Employees can only create tasks for themselves")
    if u.role == "team_member" and not body.is_shared:
        raise HTTPException(403, "Team members can only create shared tasks")
    target = await db.users.find_one({"id": body.assigned_to_user_id, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not target:
        raise HTTPException(404, "Assignee not found in company")
    if u.role == "supervisor" and target.get("supervisor_id") != u.user_id and body.assigned_to_user_id != u.user_id:
        raise HTTPException(403, "Supervisor can only assign to own team members")
    if u.role == "developer" and body.assigned_to_user_id != u.user_id and target.get("team_id") != u.team_id:
        raise HTTPException(403, "Developers can only assign within their own team")
    if u.role == "team_member" and body.assigned_to_user_id != u.user_id and target.get("team_id") != u.team_id:
        raise HTTPException(403, "Team members can only share tasks within their own team")
    if not body.title.strip():
        raise HTTPException(400, "Title is required")
    if body.shared_with_user_ids:
        n = await db.users.count_documents({"company_id": u.company_id, "id": {"$in": body.shared_with_user_ids}})
        if n != len(set(body.shared_with_user_ids)):
            raise HTTPException(400, "shared_with_user_ids contains users outside this company")

    tid = gen_id()
    doc = {
        "id": tid, "company_id": u.company_id,
        "title": body.title, "description": body.description,
        "assigned_to_user_id": body.assigned_to_user_id,
        "created_by_user_id": u.user_id,
        "team_id": target.get("team_id"),
        "status": "todo",
        "priority": body.priority if body.priority in PRIORITIES else "medium",
        "type": body.type,
        "due_date": body.due_date,
        "is_recurring": body.is_recurring,
        "recurrence_rule": body.recurrence_rule,
        "is_shared": body.is_shared,
        "shared_with_user_ids": body.shared_with_user_ids,
        "blocker_text": None,
        "acknowledged_at": None,
        "archived": False,
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    # Employees and team members can't set critical
    if u.role in ("employee", "team_member") and doc["priority"] == "critical":
        doc["priority"] = "high"
    await db.tasks.insert_one(doc)
    await audit(u.company_id, "task_created", u.user_id, body.assigned_to_user_id, tid, None, doc)
    if body.assigned_to_user_id != u.user_id:
        await notify(u.company_id, body.assigned_to_user_id, "task_assigned",
                     f"New task '{body.title}' assigned by {u.name} (Priority: {doc['priority']})", tid)
    doc.pop("_id", None)
    return doc

@api.get("/tasks")
async def list_tasks(u: TokenUser = Depends(current_user), status_: Optional[str] = Query(None, alias="status"), priority: Optional[str] = None, scope: str = "auto"):
    q: Dict[str, Any] = {"company_id": u.company_id, "archived": {"$ne": True}}
    if u.role == "employee":
        q["$or"] = [{"assigned_to_user_id": u.user_id}, {"shared_with_user_ids": u.user_id}]
    elif u.role == "team_member":
        q["$or"] = [{"assigned_to_user_id": u.user_id}, {"shared_with_user_ids": u.user_id}, {"is_shared": True, "team_id": u.team_id}]
    elif u.role == "developer":
        q["$or"] = [{"type": "technical", "team_id": u.team_id}, {"assigned_to_user_id": u.user_id}]
    elif u.role == "supervisor":
        # tasks for users they supervise OR tasks they own
        team_users = await db.users.find({"supervisor_id": u.user_id, "company_id": u.company_id}, {"id": 1, "_id": 0}).to_list(2000)
        ids = [x["id"] for x in team_users] + [u.user_id]
        q["assigned_to_user_id"] = {"$in": ids}
    if status_:
        q["status"] = status_
    if priority:
        q["priority"] = priority
    items = await db.tasks.find(q, {"_id": 0}).sort("created_at", -1).to_list(2000)
    return items

@api.get("/tasks/{tid}")
async def get_task(tid: str, u: TokenUser = Depends(current_user)):
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t or not await can_view_task(u, t):
        raise HTTPException(404, "Task not found")
    return t

@api.patch("/tasks/{tid}")
async def update_task(tid: str, body: TaskUpdateIn, u: TokenUser = Depends(current_user)):
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    # permissions
    is_owner = t["assigned_to_user_id"] == u.user_id
    is_shared_member = t.get("is_shared") and u.user_id in t.get("shared_with_user_ids", [])
    if not (await can_manage_task(u, t) or is_owner or is_shared_member):
        raise HTTPException(403, "Not allowed to edit this task")
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if "status" in updates and updates["status"] not in TASK_STATUSES:
        raise HTTPException(400, f"Invalid status; use one of {TASK_STATUSES}")
    if "title" in updates and not updates["title"].strip():
        raise HTTPException(400, "Title cannot be empty")
    if not updates:
        return t
    updates["updated_at"] = now_iso()
    await db.tasks.update_one({"id": tid}, {"$set": updates})
    await audit(u.company_id, "task_updated", u.user_id, t["assigned_to_user_id"], tid, {k: t.get(k) for k in updates.keys()}, updates)
    if t["assigned_to_user_id"] != u.user_id:
        await notify(u.company_id, t["assigned_to_user_id"], "task_updated",
                     f"Task '{t['title']}' was updated by {u.name}", tid)
    # recurring: if newly marked done & recurring, create next instance (once)
    if updates.get("status") == "done" and t.get("status") != "done" and t.get("is_recurring"):
        await _create_recurring_next(t, u)
    for hook in TASK_UPDATE_HOOKS:
        try:
            await hook(t, updates, u)
        except Exception:
            log.exception("task update hook failed")
    t2 = await db.tasks.find_one({"id": tid}, {"_id": 0})
    return t2

async def _create_recurring_next(t: dict, u: TokenUser):
    rule = t.get("recurrence_rule") or "daily"
    try:
        d = datetime.fromisoformat(t.get("due_date")) if t.get("due_date") else datetime.now(timezone.utc)
    except Exception:
        d = datetime.now(timezone.utc)
    if rule == "weekly": d += timedelta(days=7)
    elif rule == "monthly":
        # same day next month, clamped to the month's last day
        import calendar
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        d = d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))
    else: d += timedelta(days=1)  # daily / unknown
    new_doc = {**t, "id": gen_id(), "status": "todo", "due_date": d.isoformat(), "blocker_text": None,
               "created_at": now_iso(), "updated_at": now_iso(), "acknowledged_at": None}
    new_doc.pop("_id", None)
    await db.tasks.insert_one(new_doc)

@api.post("/tasks/{tid}/priority")
async def change_priority(tid: str, body: PriorityChangeIn, u: TokenUser = Depends(current_user)):
    if body.new_priority not in PRIORITIES:
        raise HTTPException(400, "Invalid priority")
    if len(body.reason.strip()) < 10:
        raise HTTPException(400, "Reason must be at least 10 characters")
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    old_p = t["priority"]
    # Role gating
    if u.role == "employee":
        if t["assigned_to_user_id"] != u.user_id:
            raise HTTPException(403, "Cannot change others' tasks")
        allowed = {"low": ["medium"], "medium": ["high"], "high": [], "critical": []}
        if body.new_priority not in allowed.get(old_p, []):
            raise HTTPException(403, "Employees can only escalate Low→Medium or Medium→High")
    elif u.role == "team_member":
        if not (t.get("is_shared") and await can_view_task(u, t)):
            raise HTTPException(403, "Only shared tasks you can see")
        if body.new_priority == "critical":
            raise HTTPException(403, "Team members cannot set Critical")
    elif not await can_manage_task(u, t):
        raise HTTPException(403, "You cannot change the priority of this task")
    # Sacrificed tasks must belong to the same assignee and be manageable by the caller
    sacrificed: List[dict] = []
    if body.requires_sacrifice and body.sacrificed_task_ids:
        if tid in body.sacrificed_task_ids:
            raise HTTPException(400, "A task cannot be sacrificed for itself")
        sacrificed = await db.tasks.find({"id": {"$in": body.sacrificed_task_ids}, "company_id": u.company_id,
                                          "assigned_to_user_id": t["assigned_to_user_id"], "archived": {"$ne": True}},
                                         {"_id": 0}).to_list(100)
        if len(sacrificed) != len(set(body.sacrificed_task_ids)):
            raise HTTPException(400, "Sacrificed tasks must be active tasks of the same assignee")
        for s_ in sacrificed:
            if not (await can_manage_task(u, s_) or s_["assigned_to_user_id"] == u.user_id):
                raise HTTPException(403, f"Not allowed to deprioritise '{s_['title']}'")

    # Update task
    await db.tasks.update_one({"id": tid}, {"$set": {"priority": body.new_priority, "updated_at": now_iso(), "acknowledged_at": None}})
    # Sacrifice tasks
    for s_ in sacrificed:
        sid = s_["id"]
        await db.tasks.update_one({"id": sid, "company_id": u.company_id}, {"$set": {"priority": "low", "updated_at": now_iso()}})
        await audit(u.company_id, "priority_changed", u.user_id, s_["assigned_to_user_id"], sid, {"priority": s_["priority"]}, {"priority": "low", "reason": f"Deprioritised to accommodate {t['title']}"}, body.reason)
    # Log
    change_id = gen_id()
    await db.priority_changes.insert_one({
        "id": change_id, "company_id": u.company_id, "task_id": tid,
        "changed_by_user_id": u.user_id, "old_priority": old_p, "new_priority": body.new_priority,
        "reason": body.reason, "affected_users": [t["assigned_to_user_id"]], "timestamp": now_iso(),
        "sacrificed_task_ids": [s_["id"] for s_ in sacrificed],
    })
    await audit(u.company_id, "priority_changed", u.user_id, t["assigned_to_user_id"], tid,
                {"priority": old_p}, {"priority": body.new_priority}, body.reason)
    # Notifications
    msg = f"PRIORITY UPDATE: '{t['title']}' changed from {old_p} → {body.new_priority} by {u.name}. Reason: {body.reason}"
    await notify(u.company_id, t["assigned_to_user_id"], "priority_changed", msg, tid)
    # Conflict alert: multiple criticals
    if body.new_priority == "critical":
        crit_count = await db.tasks.count_documents({"company_id": u.company_id, "assigned_to_user_id": t["assigned_to_user_id"], "priority": "critical", "status": {"$ne": "done"}, "archived": {"$ne": True}})
        if crit_count >= 2:
            # supervisor + hr
            sup_id = (await db.users.find_one({"id": t["assigned_to_user_id"], "company_id": u.company_id}, {"_id": 0, "supervisor_id": 1}) or {}).get("supervisor_id")
            if sup_id:
                await notify(u.company_id, sup_id, "conflict_alert", f"Conflict: user has {crit_count} critical tasks simultaneously", tid)
            hrs = await db.users.find({"company_id": u.company_id, "role": "hr"}, {"_id": 0, "id": 1}).to_list(20)
            for h in hrs:
                await notify(u.company_id, h["id"], "conflict_alert", f"Conflict: a user has {crit_count} critical tasks", tid)
    return {"ok": True, "change_id": change_id, "new_priority": body.new_priority}

@api.post("/tasks/{tid}/acknowledge")
async def acknowledge_task(tid: str, u: TokenUser = Depends(current_user)):
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    if t["assigned_to_user_id"] != u.user_id:
        raise HTTPException(403, "Not your task")
    await db.tasks.update_one({"id": tid}, {"$set": {"acknowledged_at": now_iso()}})
    return {"ok": True}

@api.post("/tasks/{tid}/archive")
async def archive_task(tid: str, body: ArchiveIn, u: TokenUser = Depends(current_user)):
    if u.role not in ("super_admin","hr","supervisor","developer"):
        raise HTTPException(403, "Not allowed")
    if len(body.reason.strip()) < 5:
        raise HTTPException(400, "Reason required (min 5 chars)")
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    if not await can_manage_task(u, t):
        raise HTTPException(403, "Not allowed to archive this task")
    await db.tasks.update_one({"id": tid}, {"$set": {"archived": True, "archive_reason": body.reason, "updated_at": now_iso()}})
    await audit(u.company_id, "task_archived", u.user_id, t["assigned_to_user_id"], tid, None, {"archived": True}, body.reason)
    await notify(u.company_id, t["assigned_to_user_id"], "task_archived", f"Task '{t['title']}' was archived by {u.name}. Reason: {body.reason}", tid)
    return {"ok": True}

@api.post("/tasks/{tid}/restore")
async def restore_task(tid: str, u: TokenUser = Depends(require_roles("super_admin","hr","supervisor"))):
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    if not await can_manage_task(u, t):
        raise HTTPException(403, "Not allowed to restore this task")
    await db.tasks.update_one({"id": tid}, {"$set": {"archived": False, "updated_at": now_iso()}})
    await audit(u.company_id, "task_restored", u.user_id, t["assigned_to_user_id"], tid, None, {"archived": False})
    return {"ok": True}

@api.get("/tasks-archived")
async def list_archived(u: TokenUser = Depends(require_roles("super_admin","hr","supervisor"))):
    q: Dict[str, Any] = {"company_id": u.company_id, "archived": True}
    if u.role == "supervisor":
        q["assigned_to_user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    items = await db.tasks.find(q, {"_id": 0}).to_list(1000)
    return items

# ---------- DAILY UPDATES ----------
@api.post("/daily-updates")
async def submit_daily_update(body: DailyUpdateIn, u: TokenUser = Depends(current_user)):
    if not body.raw_message.strip():
        raise HTTPException(400, "Message is required")
    if body.mood_score is not None and not (1 <= body.mood_score <= 5):
        raise HTTPException(400, "mood_score must be between 1 and 5")
    today = today_utc().isoformat()
    tasks = await db.tasks.find({"company_id": u.company_id, "archived": {"$ne": True},
                                 "$or": [{"assigned_to_user_id": u.user_id}, {"shared_with_user_ids": u.user_id}]},
                                {"_id": 0}).to_list(500)
    own_ids = {t["id"] for t in tasks}
    # Only the user's own (or shared-with-them) tasks can be moved by a daily update
    body.completed_task_ids = [x for x in body.completed_task_ids if x in own_ids]
    body.in_progress_task_ids = [x for x in body.in_progress_task_ids if x in own_ids and x not in body.completed_task_ids]
    already_today = await db.daily_updates.find_one({"company_id": u.company_id, "user_id": u.user_id, "date": today}, {"_id": 0, "id": 1})
    ai = await ai_parse_update(body.raw_message, [t for t in tasks if t["assigned_to_user_id"] == u.user_id])
    doc = {
        "id": gen_id(), "company_id": u.company_id, "user_id": u.user_id, "date": today,
        "raw_message": body.raw_message,
        "completed_task_ids": body.completed_task_ids, "in_progress_task_ids": body.in_progress_task_ids,
        "blocker_text": body.blocker_text, "mood_score": body.mood_score or ai["mood_score"],
        "urgency": ai["urgency"], "ai_summary": ai["summary"], "ai_reply": ai["ai_reply"],
        "language": ai["language"], "submitted_at": now_iso(),
    }
    # upsert per (user, date)
    await db.daily_updates.update_one({"company_id": u.company_id, "user_id": u.user_id, "date": today}, {"$set": doc}, upsert=True)
    # mark tasks done/in_progress
    for tid in body.completed_task_ids:
        prev = next(t for t in tasks if t["id"] == tid)
        await db.tasks.update_one({"id": tid, "company_id": u.company_id}, {"$set": {"status": "done", "updated_at": now_iso()}})
        if prev.get("status") != "done" and prev.get("is_recurring"):
            await _create_recurring_next(prev, u)
    for tid in body.in_progress_task_ids:
        await db.tasks.update_one({"id": tid, "company_id": u.company_id}, {"$set": {"status": "in_progress", "updated_at": now_iso()}})
    # Streak: only the first update of the day counts
    yesterday = (today_utc() - timedelta(days=1)).isoformat()
    yest = await db.daily_updates.find_one({"company_id": u.company_id, "user_id": u.user_id, "date": yesterday}, {"_id": 0})
    user_doc = await db.users.find_one({"id": u.user_id}, {"_id": 0})
    if already_today:
        new_streak = max(user_doc.get("streak_count", 0), 1)
    else:
        new_streak = (user_doc.get("streak_count", 0) + 1) if yest else 1
    badges = set(user_doc.get("badges", []))
    if new_streak >= 7: badges.add("7-day streak")
    if new_streak >= 30: badges.add("30-day streak")
    if new_streak >= 90: badges.add("90-day streak")
    await db.users.update_one({"id": u.user_id}, {"$set": {"streak_count": new_streak, "badges": list(badges)}})
    # Notify supervisor about blocker
    if body.blocker_text:
        sup = user_doc.get("supervisor_id")
        if sup:
            await notify(u.company_id, sup, "blocker_reported", f"{u.name} reported a blocker: {body.blocker_text[:120]}", None)
    return {"ok": True, "ai_reply": ai["ai_reply"], "summary": ai["summary"], "streak": new_streak}

@api.get("/daily-updates")
async def list_daily_updates(u: TokenUser = Depends(current_user), user_id: Optional[str] = None, days: int = 30):
    q = {"company_id": u.company_id}
    if u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    elif u.role == "supervisor":
        allowed = await supervised_ids(u) + [u.user_id]
        q["user_id"] = {"$in": allowed}
        if user_id:
            if user_id not in allowed:
                raise HTTPException(403, "Not one of your reports")
            q["user_id"] = user_id
    if user_id and u.role in ("hr", "super_admin"):
        q["user_id"] = user_id
    days = max(1, min(days, 366))
    q["date"] = {"$gte": (today_utc() - timedelta(days=days)).isoformat()}
    items = await db.daily_updates.find(q, {"_id": 0}).sort("date", -1).to_list(500)
    return items

# ---------- LEAVES ----------
@api.post("/leaves")
async def request_leave(body: LeaveIn, u: TokenUser = Depends(current_user)):
    try:
        sd, ed = date.fromisoformat(body.start_date[:10]), date.fromisoformat(body.end_date[:10])
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    if ed < sd:
        raise HTTPException(400, "end_date must be on or after start_date")
    body.start_date, body.end_date = sd.isoformat(), ed.isoformat()
    lid = gen_id()
    doc = {"id": lid, "company_id": u.company_id, "user_id": u.user_id,
           "start_date": body.start_date, "end_date": body.end_date, "leave_type": body.leave_type,
           "reason": body.reason, "status": "pending", "created_at": now_iso()}
    await db.leaves.insert_one(doc)
    user_doc = await db.users.find_one({"id": u.user_id}, {"_id": 0})
    sup = user_doc.get("supervisor_id")
    if sup:
        await notify(u.company_id, sup, "leave_requested", f"{u.name} requested leave {body.start_date} → {body.end_date}", None)
    doc.pop("_id", None)
    return doc

@api.get("/leaves")
async def list_leaves(u: TokenUser = Depends(current_user)):
    q = {"company_id": u.company_id}
    if u.role == "supervisor":
        q["user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    elif u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    items = await db.leaves.find(q, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items

@api.post("/leaves/{lid}/approve")
async def approve_leave(lid: str, body: LeaveApproveIn, u: TokenUser = Depends(require_roles("supervisor","hr","super_admin"))):
    leave = await db.leaves.find_one({"id": lid, "company_id": u.company_id}, {"_id": 0})
    if not leave:
        raise HTTPException(404, "Leave not found")
    if leave["user_id"] == u.user_id:
        raise HTTPException(403, "You cannot approve your own leave")
    if u.role == "supervisor" and leave["user_id"] not in await supervised_ids(u):
        raise HTTPException(403, "You can only decide leave for your own reports")
    if leave.get("status") != "pending":
        raise HTTPException(400, f"Leave already {leave.get('status')}")
    await db.leaves.update_one({"id": lid}, {"$set": {"status": "approved" if body.approved else "rejected", "approved_by": u.user_id, "approval_note": body.note, "decided_at": now_iso()}})
    await audit(u.company_id, "leave_decided", u.user_id, leave["user_id"], None, {"status": "pending"},
                {"status": "approved" if body.approved else "rejected"}, body.note)
    await notify(u.company_id, leave["user_id"], "leave_decision", f"Your leave request was {'approved' if body.approved else 'rejected'} by {u.name}", None)
    return {"ok": True}

# ---------- NOTIFICATIONS ----------
@api.get("/notifications")
async def list_notifications(u: TokenUser = Depends(current_user)):
    items = await db.notifications.find({"company_id": u.company_id, "user_id": u.user_id}, {"_id": 0}).sort("created_at", -1).limit(200).to_list(200)
    return items

@api.post("/notifications/{nid}/read")
async def mark_notification_read(nid: str, u: TokenUser = Depends(current_user)):
    await db.notifications.update_one({"id": nid, "user_id": u.user_id, "company_id": u.company_id}, {"$set": {"read": True}})
    return {"ok": True}

@api.post("/notifications/read-all")
async def mark_all_read(u: TokenUser = Depends(current_user)):
    await db.notifications.update_many({"user_id": u.user_id, "company_id": u.company_id}, {"$set": {"read": True}})
    return {"ok": True}

# ---------- AUDIT LOG ----------
@api.get("/audit-log")
async def list_audit(u: TokenUser = Depends(current_user), action: Optional[str] = None, user_id: Optional[str] = None, limit: int = 200):
    q = {"company_id": u.company_id}
    limit = max(1, min(limit, 1000))
    if u.role in ("employee", "team_member", "developer"):
        # only entries about their own tasks or their own account
        my_tasks = await db.tasks.find({"company_id": u.company_id, "assigned_to_user_id": u.user_id}, {"_id": 0, "id": 1}).to_list(5000)
        q["$or"] = [{"task_id": {"$in": [t["id"] for t in my_tasks]}}, {"target_user_id": u.user_id}, {"performed_by_user_id": u.user_id}]
    elif u.role == "supervisor":
        q["$or"] = [{"target_user_id": {"$in": await supervised_ids(u) + [u.user_id]}}, {"performed_by_user_id": u.user_id}]
    if action: q["action_type"] = action
    if user_id and u.role in ("hr", "super_admin"):
        q["$or"] = [{"performed_by_user_id": user_id}, {"target_user_id": user_id}]
    items = await db.audit_log.find(q, {"_id": 0}).sort("timestamp", -1).limit(limit).to_list(limit)
    def _scrub(v):
        if isinstance(v, dict): return {k: _scrub(x) for k, x in v.items() if k != "_id"}
        if isinstance(v, list): return [_scrub(x) for x in v]
        try:
            from bson import ObjectId
            if isinstance(v, ObjectId): return str(v)
        except Exception: pass
        return v
    return [_scrub(i) for i in items]

# ---------- DASHBOARDS ----------
@api.get("/dashboard/summary")
async def dashboard_summary(u: TokenUser = Depends(current_user)):
    cid = u.company_id
    today = today_utc().isoformat()
    # role-scoped task counts
    base = {"company_id": cid, "archived": {"$ne": True}}
    if u.role == "supervisor":
        ids = await supervised_ids(u) + [u.user_id]
        base["assigned_to_user_id"] = {"$in": ids}
    elif u.role in ("employee", "team_member"):
        base["$or"] = [{"assigned_to_user_id": u.user_id}, {"shared_with_user_ids": u.user_id}]
    elif u.role == "developer":
        base["$or"] = [{"type": "technical", "team_id": u.team_id}, {"assigned_to_user_id": u.user_id}]

    open_tasks = await db.tasks.count_documents({**base, "status": {"$ne": "done"}})
    critical = await db.tasks.count_documents({**base, "priority": "critical", "status": {"$ne": "done"}})
    high = await db.tasks.count_documents({**base, "priority": "high", "status": {"$ne": "done"}})
    done_today_q = {**base, "status": "done"}
    done = await db.tasks.count_documents(done_today_q)
    # People-level stats: company-wide for HR/admin, own reports for supervisors, self for everyone else
    people_q: Dict[str, Any] = {"company_id": cid}
    if u.role == "supervisor":
        people_q["user_id"] = {"$in": ids}
    elif u.role not in ("hr", "super_admin"):
        people_q["user_id"] = u.user_id
    updates_today = await db.daily_updates.count_documents({**people_q, "date": today})
    on_leave_today = await db.leaves.count_documents({**people_q, "status": "approved", "start_date": {"$lte": today}, "end_date": {"$gte": today}})
    # avg mood today
    ups = await db.daily_updates.find({**people_q, "date": today}, {"_id": 0, "mood_score": 1}).to_list(5000)
    avg_mood = round(sum([x.get("mood_score", 3) for x in ups]) / len(ups), 2) if ups else 0
    # blockers
    blockers = await db.daily_updates.count_documents({**people_q, "date": today, "blocker_text": {"$nin": [None, ""]}})
    return {
        "open_tasks": open_tasks, "critical": critical, "high": high, "done_total": done,
        "updates_today": updates_today, "avg_mood_today": avg_mood, "blockers_today": blockers,
        "on_leave_today": on_leave_today,
    }

@api.get("/dashboard/digest")
async def dashboard_digest(u: TokenUser = Depends(require_roles("hr","super_admin","supervisor"))):
    text = await ai_digest(u.company_id)
    return {"digest": text, "generated_at": now_iso()}

@api.get("/dashboard/leaderboard")
async def leaderboard(u: TokenUser = Depends(current_user)):
    # weekly: count tasks done in last 7 days per user
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    pipeline = [
        {"$match": {"company_id": u.company_id, "status": "done", "updated_at": {"$gte": cutoff}}},
        {"$group": {"_id": "$assigned_to_user_id", "completed": {"$sum": 1}}},
        {"$sort": {"completed": -1}},
        {"$limit": 10},
    ]
    rows = await db.tasks.aggregate(pipeline).to_list(10)
    out = []
    for r in rows:
        usr = await db.users.find_one({"id": r["_id"], "company_id": u.company_id}, {"_id": 0, "name": 1, "id": 1, "streak_count": 1, "role": 1, "badges": 1})
        if usr:
            out.append({**usr, "completed": r["completed"]})
    return out

# ---------- OBJECT STORAGE (S3-compatible, local disk or Emergent — see storage.py) ----------
import storage  # noqa: E402

def init_storage() -> Optional[str]:
    return storage.init()

def _storage_missing(e: Exception) -> bool:
    if isinstance(e, FileNotFoundError):
        return True
    code = getattr(getattr(e, "response", None), "status_code", None)
    if code == 404:
        return True
    err = getattr(e, "response", None)
    return isinstance(err, dict) and err.get("Error", {}).get("Code") in ("NoSuchKey", "404")

def put_object(path: str, data: bytes, content_type: str) -> dict:
    try:
        return storage.put(path, data, content_type)
    except storage.StorageUnavailable:
        raise HTTPException(503, "File storage is not configured")

def get_object(path: str):
    try:
        return storage.get(path)
    except storage.StorageUnavailable:
        raise HTTPException(503, "File storage is not configured")
    except Exception as e:
        if _storage_missing(e):
            raise HTTPException(404, "File not found in storage")
        raise

def delete_object(path: str) -> bool:
    """Best-effort hard delete from object storage (used by the GDPR purge)."""
    return storage.delete(path)

MIME_BY_EXT = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
               "pdf": "application/pdf", "gif": "image/gif", "webp": "image/webp"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# First bytes of each allowed type, so a renamed HTML/SVG file cannot be served as an "image".
_MAGIC = {"jpg": [b"\xff\xd8\xff"], "jpeg": [b"\xff\xd8\xff"], "png": [b"\x89PNG\r\n\x1a\n"],
          "pdf": [b"%PDF-"], "gif": [b"GIF87a", b"GIF89a"], "webp": [b"RIFF"]}

@api.post("/files/upload")
async def upload_file(file: UploadFile = File(...), task_id: Optional[str] = Query(None),
                      daily_update_date: Optional[str] = Query(None),
                      u: TokenUser = Depends(current_user)):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, "File exceeds 5MB")
    ext = (file.filename or "bin").rsplit(".", 1)[-1].lower()
    if ext not in MIME_BY_EXT:
        raise HTTPException(400, f"Unsupported file type .{ext} — allowed: jpg/png/pdf/gif/webp")
    if not any(data.startswith(m) for m in _MAGIC[ext]) or (ext == "webp" and data[8:12] != b"WEBP"):
        raise HTTPException(400, "File content does not match its extension")
    if task_id:
        t = await db.tasks.find_one({"id": task_id, "company_id": u.company_id}, {"_id": 0})
        if not t or not await can_view_task(u, t):
            raise HTTPException(404, "Task not found")
    fid = gen_id()
    path = f"{APP_NAME}/{u.company_id}/{u.user_id}/{fid}.{ext}"
    result = await asyncio.to_thread(put_object, path, data, MIME_BY_EXT[ext])
    doc = {
        "id": fid, "company_id": u.company_id, "user_id": u.user_id,
        "storage_path": result["path"], "original_filename": file.filename,
        "content_type": MIME_BY_EXT[ext], "size": result.get("size", len(data)),
        "task_id": task_id, "daily_update_date": daily_update_date,
        "is_deleted": False, "created_at": now_iso(),
    }
    await db.attachments.insert_one(doc)
    doc.pop("_id", None)
    return doc

async def _can_view_attachment(u: TokenUser, rec: dict) -> bool:
    if rec["company_id"] != u.company_id:
        return False
    if u.role in ("hr", "super_admin") or rec["user_id"] == u.user_id:
        return True
    if u.role == "supervisor" and rec["user_id"] in await supervised_ids(u):
        return True
    if rec.get("task_id"):
        t = await db.tasks.find_one({"id": rec["task_id"], "company_id": u.company_id}, {"_id": 0})
        return bool(t) and await can_view_task(u, t)
    return False

@api.get("/files/{file_id}")
async def serve_file(file_id: str, auth: Optional[str] = Query(None),
                     authorization: Optional[str] = Header(None)):
    # Authenticate via header OR ?auth=token (for <img src>)
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1]
    elif auth:
        token = auth
    if not token:
        raise HTTPException(401, "Missing token")
    u = await user_from_token(token)
    rec = await db.attachments.find_one({"id": file_id, "is_deleted": False}, {"_id": 0})
    if not rec or not await _can_view_attachment(u, rec):
        raise HTTPException(404, "Not found")
    data, ct = await asyncio.to_thread(get_object, rec["storage_path"])
    return Response(content=data, media_type=rec.get("content_type", ct),
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                             "Content-Security-Policy": "default-src 'none'; sandbox"})

@api.get("/files")
async def list_files(u: TokenUser = Depends(current_user), task_id: Optional[str] = None,
                     daily_update_date: Optional[str] = None):
    q: Dict[str, Any] = {"company_id": u.company_id, "is_deleted": False}
    if task_id: q["task_id"] = task_id
    if daily_update_date: q["daily_update_date"] = daily_update_date
    if u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    elif u.role == "supervisor":
        q["user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    items = await db.attachments.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    return items

@api.delete("/files/{file_id}")
async def delete_file(file_id: str, u: TokenUser = Depends(current_user)):
    rec = await db.attachments.find_one({"id": file_id, "company_id": u.company_id}, {"_id": 0})
    if not rec:
        raise HTTPException(404, "Not found")
    allowed = rec["user_id"] == u.user_id or u.role in ("hr", "super_admin") or (
        u.role == "supervisor" and rec["user_id"] in await supervised_ids(u))
    if not allowed:
        raise HTTPException(403, "Not allowed")
    await db.attachments.update_one({"id": file_id}, {"$set": {"is_deleted": True}})
    return {"ok": True}

# ---------- TELEGRAM BOT (live once TELEGRAM_BOT_TOKEN env set) ----------
class TelegramLinkIn(BaseModel):
    telegram_id: Optional[str] = None  # backward compat: legacy field
    telegram_username: Optional[str] = None  # @handle (without or with @)
    telegram_chat_id: Optional[str] = None  # numeric chat_id

@api.post("/telegram/link")
async def link_telegram(body: TelegramLinkIn, u: TokenUser = Depends(current_user)):
    """Link Telegram identity to current user. Accepts username and/or numeric chat_id.
    `telegram_id` (legacy) is treated as username if it starts with '@', else as chat_id.
    A username/chat id can belong to only one account, so nobody can hijack someone else's chat."""
    updates: Dict[str, Any] = {}
    if body.telegram_username:
        updates["telegram_username"] = _norm_tg_username(body.telegram_username)
    if body.telegram_chat_id:
        updates["telegram_chat_id"] = str(body.telegram_chat_id).strip()
    if body.telegram_id:
        v = body.telegram_id.strip()
        if v.startswith("@"):
            updates["telegram_username"] = _norm_tg_username(v)
        elif v.lstrip("-").isdigit():
            updates["telegram_chat_id"] = v
        else:
            raise HTTPException(400, "telegram_id must be an @username or a numeric chat id")
    if not updates:
        raise HTTPException(400, "Provide telegram_username and/or telegram_chat_id")
    if "telegram_chat_id" in updates and not updates["telegram_chat_id"].lstrip("-").isdigit():
        raise HTTPException(400, "telegram_chat_id must be numeric")
    clash_q = [{k: v} for k, v in updates.items()] + [{"telegram_id": v} for v in updates.values()]
    if await db.users.find_one({"$or": clash_q, "id": {"$ne": u.user_id}}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "That Telegram account is already linked to another user")
    await db.users.update_one({"id": u.user_id}, {"$set": updates})
    return {"ok": True, "updated": updates}

def _norm_tg_username(u: str) -> str:
    """Normalise '@QuestSong' / 'QuestSong' → '@questsong' (lowercase, leading @)."""
    if not u: return u
    u = u.strip()
    if not u.startswith("@"):
        u = "@" + u
    return u.lower()

def _tg_chat_id_of(user: dict) -> Optional[str]:
    """Return the best chat_id we have for a user (numeric preferred)."""
    cid = user.get("telegram_chat_id") or user.get("telegram_id")
    if not cid:
        return None
    cid = str(cid).strip()
    return cid if (cid.lstrip("-").isdigit() or cid.startswith("@")) else None

def tg_send(chat_id: str, text: str) -> bool:
    """Send a Telegram message. chat_id must be numeric — fail silently for usernames/phones."""
    if not TELEGRAM_BOT_TOKEN:
        log.info(f"[TG MOCK] → {chat_id}: {text[:120]}")
        return False
    if not chat_id:
        return False
    cid = str(chat_id).strip()
    # Bot API requires numeric chat_id for private users (or @channel for channels)
    if not (cid.lstrip("-").isdigit() or cid.startswith("@")):
        log.info(f"[TG SKIP] non-numeric chat_id '{cid}' — waiting for /start to capture it")
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        r = requests.post(url, json={"chat_id": cid, "text": text, "parse_mode": "Markdown"}, timeout=10)
        if r.status_code == 400:
            # Usually unbalanced Markdown from user/AI text — resend as plain text
            r = requests.post(url, json={"chat_id": cid, "text": text}, timeout=10)
        return r.status_code == 200
    except Exception as e:
        log.warning(f"TG send failed: {e.__class__.__name__}")  # never log the URL (contains the bot token)
        return False

async def tg_send_async(chat_id: Optional[str], text: str) -> bool:
    return await asyncio.to_thread(tg_send, chat_id, text)

async def _tg_handle_command(user: dict, text: str) -> str:
    """Returns the reply text. Handles role-aware commands."""
    cmd = text.strip().lower()
    # Normalise slash commands → keyword form
    SLASH_MAP = {
        "/tasks": "my tasks", "/task": "my tasks", "/mytasks": "my tasks",
        "/acknowledge": "acknowledge", "/ack": "acknowledge",
        "/leave": "leave tomorrow", "/teamstatus": "team status",
        "/teammood": "team mood today", "/pendingleaves": "pending leaves",
        "/criticaltasks": "critical tasks",
    }
    # Special: /newtask handled below — keep raw, do NOT map it
    if raw_command := text.strip().split()[0].lower() if text.strip() else "":
        if raw_command in ("/newtask", "/task") and len(text.strip().split()) > 1:
            pass  # will be handled by NEW_PREFIXES below
        elif cmd in SLASH_MAP:
            cmd = SLASH_MAP[cmd]
    else:
        if cmd in SLASH_MAP:
            cmd = SLASH_MAP[cmd]
    role = user["role"]
    cid = user["company_id"]
    name = user["name"]

    for hook in TELEGRAM_COMMAND_HOOKS:
        hooked = await hook(user, text)
        if hooked is not None:
            return hooked

    if cmd in ("/start", "start", "hi", "hello"):
        return (f"Hi {name}! I'm your WorkLog assistant. Try:\n"
                "• /tasks — list your open tasks\n"
                "• /newtask <title> — add a new task (or 'new task: review Q4 budget by Friday, high')\n"
                "• /acknowledge — acknowledge a critical task\n"
                "• /leave — request leave for tomorrow\n"
                "• Or just describe your day in any language and I'll log it.")

    # ── NEW TASK creation ──
    NEW_PREFIXES = ("/newtask ", "/newtask\n", "/task ", "/task\n",
                    "new task:", "newtask:", "add task:", "create task:", "task:")
    raw = text.strip()
    raw_low = raw.lower()
    prefix_hit = None
    for p in NEW_PREFIXES:
        if raw_low.startswith(p):
            prefix_hit = p; break
    if cmd in ("/newtask", "/task", "newtask", "new task", "add task"):
        return ("To add a task send:\n`/newtask Review Q4 budget by Friday, high priority`\n"
                "Or simply: `new task: prep slides for Monday`")
    if prefix_hit:
        # Strip the prefix from the original text (preserve case)
        body_text = raw[len(prefix_hit):].strip()
        if not body_text:
            return "Please include a title — e.g. `/newtask Prep deck for Monday`"
        # Role gating mirrors POST /api/tasks
        if role == "team_member":
            return "Team Members can only create *shared* tasks. Please use the web app for that."
        # Try AI extraction; fall back to plain title
        title, priority, due_iso, task_type = body_text, "medium", None, "general"
        ai_out = None
        try:
            ai_out = await asyncio.to_thread(
                _gemini_call,
                ("You extract task fields from one short message. Return strict JSON with keys: "
                 "title (string), priority (low|medium|high|critical, default medium), "
                 "due_date_iso (YYYY-MM-DD or null), task_type (technical|operational|hr|general, default general). "
                 "If user says 'tomorrow' use tomorrow's date in ISO. Reply ONLY JSON."),
                f"Today is {today_utc().isoformat()}. Message: {body_text}",
            )
        except Exception:
            ai_out = None
        if ai_out:
            t = ai_out.strip()
            if t.startswith("```"):
                parts = t.split("```")
                if len(parts) >= 2:
                    t = parts[1]
                    if t.startswith("json"): t = t[4:]
                    t = t.strip()
            try:
                data = json.loads(t)
                title = (data.get("title") or body_text).strip()
                pr = (data.get("priority") or "medium").lower()
                if pr in ("low","medium","high","critical"):
                    priority = pr
                due_iso = data.get("due_date_iso")
                try:
                    due_iso = date.fromisoformat(str(due_iso)[:10]).isoformat() if due_iso else None
                except ValueError:
                    due_iso = None
                tt = (data.get("task_type") or "general").lower()
                if tt in ("technical","operational","hr","general"):
                    task_type = tt
            except Exception:
                pass
        # Employee cannot self-set Critical
        if role == "employee" and priority == "critical":
            priority = "high"
        # Developer constraint: only technical tasks
        if role == "developer" and task_type != "technical":
            task_type = "technical"
        tid = gen_id()
        doc = {
            "id": tid, "company_id": cid,
            "title": title, "description": "",
            "assigned_to_user_id": user["id"], "created_by_user_id": user["id"],
            "team_id": user.get("team_id"),
            "status": "todo", "priority": priority, "type": task_type,
            "due_date": due_iso,
            "is_recurring": False, "recurrence_rule": None,
            "is_shared": False, "shared_with_user_ids": [],
            "blocker_text": None, "acknowledged_at": None, "archived": False,
            "created_at": now_iso(), "updated_at": now_iso(),
        }
        await db.tasks.insert_one(doc)
        await audit(cid, "task_created", user["id"], user["id"], tid, None,
                    {"title": title, "priority": priority, "via": "telegram"})
        due_str = f" · due {due_iso}" if due_iso else ""
        return (f"✅ Task created\n"
                f"*{title}*\n"
                f"Priority: `{priority.upper()}` · Type: `{task_type}`{due_str}\n"
                "Send /tasks to see your full list.")

    if cmd in ("my tasks", "/tasks", "tasks"):
        tasks = await db.tasks.find({"company_id": cid, "assigned_to_user_id": user["id"],
                                      "archived": {"$ne": True}, "status": {"$ne": "done"}},
                                     {"_id": 0}).sort("priority", 1).to_list(20)
        if not tasks: return "You have no open tasks. Enjoy the break ☕"
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        tasks.sort(key=lambda t: order.get(t["priority"], 4))
        lines = [f"*Your open tasks ({len(tasks)}):*"]
        for t in tasks[:10]:
            lines.append(f"• [{t['priority'].upper()}] {t['title']}")
        return "\n".join(lines)

    if cmd in ("acknowledge", "ack"):
        crit = await db.tasks.find_one({"company_id": cid, "assigned_to_user_id": user["id"],
                                         "priority": "critical", "status": {"$ne": "done"},
                                         "acknowledged_at": None}, {"_id": 0})
        if not crit: return "No unacknowledged critical tasks."
        await db.tasks.update_one({"id": crit["id"]}, {"$set": {"acknowledged_at": now_iso()}})
        return f"✅ Acknowledged: {crit['title']}"

    # Exact commands only — a daily update like "I'll leave early" must not file a leave request
    if cmd in ("leave tomorrow", "leave", "request leave") and role in ("employee","team_member","developer","supervisor"):
        # quick leave register for tomorrow
        tomorrow = (today_utc() + timedelta(days=1)).isoformat()
        lid = gen_id()
        if await db.leaves.find_one({"company_id": cid, "user_id": user["id"], "start_date": tomorrow, "status": {"$in": ["pending", "approved"]}}, {"_id": 0, "id": 1}):
            return f"You already have a leave request for {tomorrow}."
        await db.leaves.insert_one({"id": lid, "company_id": cid, "user_id": user["id"],
                                     "start_date": tomorrow, "end_date": tomorrow,
                                     "leave_type": "personal", "reason": "Requested via Telegram",
                                     "status": "pending", "created_at": now_iso()})
        sup_id = user.get("supervisor_id")
        if sup_id:
            await notify(cid, sup_id, "leave_requested", f"{name} requested leave for {tomorrow} via Telegram")
        return f"Leave request submitted for {tomorrow}. Awaiting supervisor approval."

    if role in ("supervisor", "hr", "super_admin") and "team status" in cmd:
        today_ = today_utc().isoformat()
        if role == "supervisor":
            team = await db.users.find({"company_id": cid, "supervisor_id": user["id"], "active": True}, {"_id": 0, "id": 1, "name": 1}).to_list(500)
        else:
            team = await db.users.find({"company_id": cid, "role": {"$nin": ["super_admin"]}, "active": True}, {"_id": 0, "id": 1, "name": 1}).to_list(5000)
        ups = await db.daily_updates.find({"company_id": cid, "date": today_,
                                            "user_id": {"$in": [t["id"] for t in team]}},
                                           {"_id": 0}).to_list(500)
        upd_ids = {u["user_id"] for u in ups}
        avg = round(sum([u.get("mood_score",3) for u in ups])/len(ups), 2) if ups else 0
        return f"*Team status today:*\nMembers: {len(team)}\nUpdates submitted: {len(ups)}\nAvg mood: {avg}/5\nMissing: {len(team)-len(upd_ids)}"

    if role in ("hr", "super_admin") and "team mood" in cmd:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
        ups = await db.daily_updates.find({"company_id": cid, "date": {"$gte": cutoff}},
                                           {"_id": 0}).to_list(1000)
        if not ups: return "No mood data in last 7 days."
        avg = round(sum([u.get("mood_score",3) for u in ups])/len(ups), 2)
        low = [u for u in ups if u.get("mood_score", 3) <= 2]
        return f"*7-day mood:* avg {avg}/5 across {len(ups)} updates. Low-mood entries: {len(low)}"

    if role in ("hr", "super_admin") and "pending leaves" in cmd:
        leaves = await db.leaves.find({"company_id": cid, "status": "pending"}, {"_id": 0}).to_list(100)
        if not leaves: return "No pending leave requests."
        lines = ["*Pending leave requests:*"]
        for l in leaves[:10]:
            usr = await db.users.find_one({"id": l["user_id"], "company_id": cid}, {"_id": 0, "name": 1}) or {}
            lines.append(f"• {usr.get('name','?')}: {l['start_date']} → {l['end_date']}")
        return "\n".join(lines)

    if role in ("supervisor", "hr", "super_admin") and "critical tasks" in cmd:
        crit_q: Dict[str, Any] = {"company_id": cid, "priority": "critical", "status": {"$ne": "done"}, "archived": {"$ne": True}}
        if role == "supervisor":
            reports = await db.users.find({"company_id": cid, "supervisor_id": user["id"]}, {"_id": 0, "id": 1}).to_list(5000)
            crit_q["assigned_to_user_id"] = {"$in": [r["id"] for r in reports] + [user["id"]]}
        crits = await db.tasks.find(crit_q, {"_id": 0}).to_list(50)
        if not crits: return "No critical tasks right now. 🎉"
        lines = [f"*{len(crits)} critical tasks:*"]
        for t in crits[:10]:
            assignee = await db.users.find_one({"id": t["assigned_to_user_id"], "company_id": cid}, {"_id": 0, "name": 1}) or {}
            lines.append(f"• {t['title']} → {assignee.get('name','?')}")
        return "\n".join(lines)

    # Default: free-text daily update → parse via AI
    tasks = await db.tasks.find({"company_id": cid, "assigned_to_user_id": user["id"],
                                  "archived": {"$ne": True}}, {"_id": 0}).to_list(50)
    ai = await ai_parse_update(text, tasks)
    today_ = today_utc().isoformat()
    await db.daily_updates.update_one(
        {"company_id": cid, "user_id": user["id"], "date": today_},
        {"$set": {"id": gen_id(), "company_id": cid, "user_id": user["id"], "date": today_,
                  "raw_message": text, "mood_score": ai["mood_score"], "urgency": ai["urgency"],
                  "ai_summary": ai["summary"], "ai_reply": ai["ai_reply"], "language": ai["language"],
                  "submitted_at": now_iso(), "completed_task_ids": [], "in_progress_task_ids": []}},
        upsert=True)
    return ai["ai_reply"]

@api.post("/telegram/webhook")
async def telegram_webhook(req: Request, x_telegram_bot_api_secret_token: Optional[str] = Header(None)):
    """Telegram inbound updates. Auto-captures numeric chat_id when a known-username user sends /start.
    Only Telegram knows TELEGRAM_WEBHOOK_SECRET (we pass it in setWebhook), so forged requests are rejected."""
    if not TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(503, "Telegram bot not configured")
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(x_telegram_bot_api_secret_token, TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(401, "Bad webhook secret")
    body = await req.json()
    msg = body.get("message") or body.get("edited_message") or {}
    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    chat_id = str(chat.get("id", "")) if chat.get("id") is not None else ""
    username_raw = frm.get("username") or chat.get("username") or ""
    username = _norm_tg_username(username_raw) if username_raw else ""
    text = msg.get("text", "")
    if not chat_id or not text:
        return {"ok": True, "ignored": True}
    if chat.get("type") not in (None, "private"):
        return {"ok": True, "ignored": True}  # group chats would expose personal data to the group

    # 1) Look up by numeric chat_id
    user = await db.users.find_one({"telegram_chat_id": chat_id, "active": True}, {"_id": 0, "password_hash": 0})
    auto_captured = False

    # 2) Fall back to legacy telegram_id storing the numeric id
    if not user:
        user = await db.users.find_one({"telegram_id": chat_id, "active": True}, {"_id": 0, "password_hash": 0})
        if user:
            await db.users.update_one({"id": user["id"]}, {"$set": {"telegram_chat_id": chat_id}})
            user["telegram_chat_id"] = chat_id

    # 3) Auto-capture: look up by username and bind numeric chat_id
    if not user and username:
        user = await db.users.find_one(
            {"$or": [{"telegram_username": username}, {"telegram_id": username}], "active": True},
            {"_id": 0, "password_hash": 0},
        )
        if user:
            await db.users.update_one({"id": user["id"]}, {"$set": {"telegram_chat_id": chat_id, "telegram_username": username}})
            user["telegram_chat_id"] = chat_id
            user["telegram_username"] = username
            auto_captured = True
            log.info(f"[TG AUTO-LINK] {username} → user {user.get('id')}")

    if not user:
        await tg_send_async(
            chat_id,
            "Hi! I don't recognise this Telegram account yet.\n\n"
            "1. Open the WorkLog app → History/Profile page\n"
            f"2. Set your Telegram username to @{username_raw} (or paste this chat id: {chat_id})\n"
            "3. Then send /start again — I'll bind automatically."
        )
        return {"ok": True, "unlinked": True}

    cmd = text.strip().lower()
    if auto_captured and cmd in ("/start", "start", "hi", "hello"):
        welcome = (
            f"✅ Telegram linked, {user['name']}!\n\n"
            "Try these commands:\n"
            "• /tasks — your open tasks\n"
            "• /newtask <title> — add a new task (e.g. /newtask Prep deck by Friday, high)\n"
            "• /acknowledge — acknowledge a critical task\n"
            "• /leave — request leave for tomorrow\n"
            "• Or just type your daily update in any language."
        )
        lang = user.get("language", "en")
        if lang != "en":
            welcome = await tg_translate_reply(welcome, lang)
        await tg_send_async(chat_id, welcome)
        return {"ok": True, "auto_linked": True}

    try:
        reply = await _tg_handle_command(user, text)
    except Exception:
        log.exception("TG handler error")
        reply = "Sorry — something went wrong on my side."
    lang = user.get("language", "en")
    if lang and lang != "en":
        reply = await tg_translate_reply(reply, lang)
    await tg_send_async(chat_id, reply)
    return {"ok": True, "mocked": not bool(TELEGRAM_BOT_TOKEN), "auto_linked": auto_captured}

# ---------- MAKE.COM CRON ENDPOINTS ----------
def _require_make_secret(secret: Optional[str]):
    if not MAKE_WEBHOOK_SECRET:
        raise HTTPException(503, "Cron endpoints disabled: MAKE_WEBHOOK_SECRET is not set")
    if not secret or not hmac.compare_digest(secret, MAKE_WEBHOOK_SECRET):
        raise HTTPException(401, "Invalid Make.com webhook secret")

def _make_secret_dep(x_make_secret: Optional[str] = Header(None), secret: Optional[str] = Query(None)):
    """Prefer the X-Make-Secret header; ?secret= is still accepted for existing scenarios (it ends up in access logs)."""
    _require_make_secret(x_make_secret or secret)

def _push_to_make(url: str, payload: dict) -> bool:
    if not url:
        return False
    try:
        r = requests.post(url, json=payload, timeout=15)
        return r.status_code < 400
    except Exception as e:
        log.warning(f"Make.com push failed: {e}")
        return False

_HR_FIELDS = {"_id": 0, "id": 1, "name": 1, "company_id": 1, "telegram_id": 1, "telegram_chat_id": 1, "telegram_username": 1, "email": 1}

async def _deliver_digest(cid: str, company_name: str, hrs: List[dict], extra: Optional[dict] = None) -> dict:
    """Generate one company's digest, notify its HR users in-app + Telegram, and push to Make.com."""
    text = await ai_digest(cid)
    for h in hrs:
        await notify(cid, h["id"], "daily_digest", text)
        chat = _tg_chat_id_of(h)
        if chat:
            await tg_send_async(chat, f"*Daily Digest — {company_name}*\n\n{text}")
    pushed = await asyncio.to_thread(_push_to_make, MAKE_DIGEST_WEBHOOK_URL, {
        "type": "daily_digest", "company_id": cid, "company_name": company_name, "digest": text,
        "hr_recipients": [{"name": h["name"], "email": h.get("email"), "telegram_id": h.get("telegram_id"),
                           "telegram_chat_id": h.get("telegram_chat_id"), "telegram_username": h.get("telegram_username")} for h in hrs],
        "generated_at": now_iso(), **(extra or {}),
    })
    return {"digest": text, "make_pushed": pushed, "hr_count": len(hrs)}

@api.post("/cron/generate-digest", dependencies=[Depends(_make_secret_dep)])
async def cron_generate_digest(req: Request, company_id: Optional[str] = Query(None)):
    """Called by Make.com. Two modes:
    1. Legacy: ?company_id=... → digest for one company.
    2. Timezone mode: body {"timezone": "Asia/Kolkata"} → digest for every company that has at least one HR/super_admin in that timezone, delivered to those HRs.
    """
    tz = None
    try:
        body = await req.json()
        tz = body.get("timezone") if isinstance(body, dict) else None
    except Exception:
        tz = None

    if tz:
        hr_users = await db.users.find({"timezone": tz, "role": {"$in": ["hr", "super_admin"]}, "active": True}, _HR_FIELDS).to_list(500)
        by_company: Dict[str, list] = {}
        for h in hr_users:
            by_company.setdefault(h["company_id"], []).append(h)
        results = []
        for cid, hrs in by_company.items():
            company = await db.companies.find_one({"id": cid}, {"_id": 0, "name": 1}) or {"name": "?"}
            r = await _deliver_digest(cid, company["name"], hrs, {"timezone": tz})
            results.append({"company": company["name"], "hr_count": len(hrs), "digest_chars": len(r["digest"])})
        return {"ok": True, "timezone": tz, "companies": len(by_company), "hr_users_matched": len(hr_users), "results": results}

    if not company_id:
        raise HTTPException(400, "company_id required when no timezone provided")
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "name": 1})
    if not company:
        raise HTTPException(404, "Company not found")
    hrs = await db.users.find({"company_id": company_id, "role": {"$in": ["hr", "super_admin"]}, "active": True}, _HR_FIELDS).to_list(50)
    r = await _deliver_digest(company_id, company["name"], hrs)
    return {"digest": r["digest"], "delivered_to": len(hrs)}

async def _run_digest_for_all_companies():
    """Scheduler job: digest per company → HR users + Make.com."""
    companies = await db.companies.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
    results = []
    for c in companies:
        try:
            hrs = await db.users.find({"company_id": c["id"], "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
            await _deliver_digest(c["id"], c["name"], hrs)
            results.append({"company_id": c["id"], "ok": True})
        except Exception as e:
            log.exception(f"Digest failed for {c['id']}")
            results.append({"company_id": c["id"], "ok": False, "error": str(e)})
    return results

def _render_weekly_pdf(company_name: str, ups: List[dict], tasks_done: int, digest: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import cm
    blockers = sum(1 for x in ups if x.get("blocker_text"))
    avg_mood = round(sum([x.get("mood_score", 3) for x in ups]) / len(ups), 2) if ups else 0
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4); w, h = A4; y = h - 2*cm
    cv.setFont("Helvetica-Bold", 18); cv.drawString(2*cm, y, f"{company_name} — Weekly Report"); y -= 1*cm
    cv.setFont("Helvetica", 10); cv.drawString(2*cm, y, f"Week ending {today_utc().isoformat()}"); y -= 1.2*cm
    cv.setFont("Helvetica-Bold", 12); cv.drawString(2*cm, y, "Summary"); y -= 0.7*cm
    cv.setFont("Helvetica", 11)
    for line in [f"Daily updates submitted: {len(ups)}", f"Tasks completed: {tasks_done}",
                 f"Blockers reported: {blockers}", f"Average mood (1-5): {avg_mood}"]:
        cv.drawString(2.3*cm, y, line); y -= 0.6*cm
    y -= 0.4*cm
    cv.setFont("Helvetica-Bold", 12); cv.drawString(2*cm, y, "AI digest"); y -= 0.7*cm
    cv.setFont("Helvetica", 10)
    for chunk in [digest[i:i+95] for i in range(0, len(digest), 95)]:
        cv.drawString(2.3*cm, y, chunk); y -= 0.5*cm
        if y < 3*cm: break
    cv.showPage(); cv.save()
    return buf.getvalue()

async def _weekly_pdf_for_company(cid: str, company_name: str) -> dict:
    """Build, store and deliver one company's weekly PDF. Shared by the scheduler, the admin button and the cron endpoint."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
    ups = await db.daily_updates.find({"company_id": cid, "date": {"$gte": cutoff}}, {"_id": 0}).to_list(5000)
    tasks_done = await db.tasks.count_documents({"company_id": cid, "status": "done", "updated_at": {"$gte": cutoff}})
    digest = await ai_digest(cid)
    pdf_bytes = await asyncio.to_thread(_render_weekly_pdf, company_name, ups, tasks_done, digest)
    day = today_utc().isoformat()
    result = await asyncio.to_thread(put_object, f"{APP_NAME}/{cid}/reports/{day}-{gen_id()[:8]}.pdf", pdf_bytes, "application/pdf")
    fid = gen_id()
    await db.attachments.insert_one({
        "id": fid, "company_id": cid, "user_id": "system",
        "storage_path": result["path"], "original_filename": f"weekly-report-{day}.pdf",
        "content_type": "application/pdf", "size": len(pdf_bytes),
        "task_id": None, "daily_update_date": None,
        "is_deleted": False, "created_at": now_iso(), "report": True,
    })
    file_url = f"{PUBLIC_BASE_URL}/api/files/{fid}" if PUBLIC_BASE_URL else f"/api/files/{fid}"
    hrs = await db.users.find({"company_id": cid, "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
    for hr_u in hrs:
        await notify(cid, hr_u["id"], "weekly_report", f"Weekly PDF report ready: /api/files/{fid}")
        chat = _tg_chat_id_of(hr_u)
        if chat:
            await tg_send_async(chat, f"Weekly report ready 📊\n{file_url}")
    blockers = sum(1 for x in ups if x.get("blocker_text"))
    avg_mood = round(sum([x.get("mood_score", 3) for x in ups]) / len(ups), 2) if ups else 0
    await asyncio.to_thread(_push_to_make, MAKE_WEEKLY_PDF_WEBHOOK_URL, {
        "type": "weekly_pdf", "company_id": cid, "company_name": company_name,
        "file_id": fid, "file_url": file_url, "size_bytes": len(pdf_bytes),
        "stats": {"updates": len(ups), "tasks_done": tasks_done, "blockers": blockers, "avg_mood": avg_mood},
        "hr_recipients": [{"name": h["name"], "email": h.get("email"), "telegram_id": h.get("telegram_id")} for h in hrs],
        "generated_at": now_iso(),
    })
    return {"ok": True, "file_id": fid, "size": len(pdf_bytes)}

async def _run_weekly_pdf_for_all_companies():
    companies = await db.companies.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
    results = []
    for c in companies:
        try:
            results.append({"company_id": c["id"], **(await _weekly_pdf_for_company(c["id"], c["name"]))})
        except Exception as e:
            log.exception(f"Weekly PDF failed for {c.get('id')}")
            results.append({"company_id": c["id"], "ok": False, "error": str(e)})
    return results

@api.post("/admin/run-digest-now")
async def admin_run_digest(u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    """Manually trigger digest for this company (testing helper)."""
    company = await db.companies.find_one({"id": u.company_id}, {"_id": 0, "name": 1}) or {"name": "?"}
    hrs = await db.users.find({"company_id": u.company_id, "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
    return await _deliver_digest(u.company_id, company["name"], hrs)

@api.post("/admin/run-weekly-pdf-now")
async def admin_run_weekly(u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    """Manually trigger the weekly PDF for the caller's company only."""
    company = await db.companies.find_one({"id": u.company_id}, {"_id": 0, "name": 1}) or {"name": "?"}
    try:
        res = await _weekly_pdf_for_company(u.company_id, company["name"])
    except HTTPException:
        raise
    except Exception as e:
        log.exception("Weekly PDF failed")
        raise HTTPException(502, f"Weekly PDF failed: {e.__class__.__name__}")
    return {"results": [res], "succeeded": 1}

@api.post("/cron/generate-weekly-pdf", dependencies=[Depends(_make_secret_dep)])
async def cron_weekly_pdf(company_id: str = Query(...)):
    """Called by Make.com Friday 6pm. Generates PDF report, uploads to storage, returns file id."""
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "name": 1})
    if not company:
        raise HTTPException(404, "Company not found")
    return await _weekly_pdf_for_company(company_id, company["name"])

# ---------- HR CRITICAL SLA WIDGET ----------
@api.get("/dashboard/sla")
async def critical_sla(u: TokenUser = Depends(require_roles("hr", "super_admin", "supervisor"))):
    """Average acknowledgement time for Critical tasks (the differentiator metric)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    scope: Dict[str, Any] = {"company_id": u.company_id, "priority": "critical"}
    if u.role == "supervisor":
        scope["assigned_to_user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    crits = await db.tasks.find({**scope, "acknowledged_at": {"$ne": None}, "updated_at": {"$gte": cutoff}}, {"_id": 0}).to_list(2000)
    times = []
    for t in crits:
        try:
            esc = await db.priority_changes.find_one({"task_id": t["id"], "company_id": u.company_id, "new_priority": "critical"},
                                                       sort=[("timestamp", -1)])
            start = datetime.fromisoformat(esc["timestamp"] if esc else t["created_at"])
            ack = datetime.fromisoformat(t["acknowledged_at"])
            if ack >= start:
                times.append((ack - start).total_seconds() / 60.0)  # minutes
        except Exception:
            continue
    unacked = await db.tasks.count_documents({**scope, "acknowledged_at": None, "status": {"$ne": "done"}, "archived": {"$ne": True}})
    avg_ack_min = round(sum(times) / len(times), 1) if times else 0
    over_30min = sum(1 for t in times if t > 30)
    return {
        "avg_ack_minutes": avg_ack_min,
        "total_critical_30d": len(crits),
        "over_30min_count": over_30min,
        "currently_unacknowledged": unacked,
        "compliance_pct": round(100 * (len(times) - over_30min) / len(times), 1) if times else 100.0,
    }

@api.get("/dashboard/mood-trend")
async def mood_trend(days: int = 30, u: TokenUser = Depends(current_user)):
    """Returns daily aggregate mood for charts. Scoped by role."""
    days = max(1, min(days, 366))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": cutoff}}
    if u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    elif u.role == "supervisor":
        q["user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    ups = await db.daily_updates.find(q, {"_id": 0, "date": 1, "mood_score": 1, "user_id": 1}).to_list(20000)
    bydate: Dict[str, list] = {}
    for u_ in ups:
        bydate.setdefault(u_["date"], []).append(u_.get("mood_score", 3))
    return [{"date": d, "avg_mood": round(sum(v)/len(v), 2), "count": len(v)} for d, v in sorted(bydate.items())]

# ---------- GDPR — Right to Delete ----------
class GDPRConfirm(BaseModel):
    confirmation_text: str  # must equal "DELETE PERMANENTLY"

@api.delete("/users/{user_id}/purge")
async def gdpr_purge(user_id: str, body: GDPRConfirm, u: TokenUser = Depends(require_roles("hr", "super_admin"))):
    """Two-step destructive purge of all data for a user. Irreversible."""
    if body.confirmation_text != "DELETE PERMANENTLY":
        raise HTTPException(400, "Confirmation phrase mismatch")
    if user_id == u.user_id:
        raise HTTPException(400, "You cannot purge your own account")
    target = await db.users.find_one({"id": user_id, "company_id": u.company_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "User not found")
    if target["role"] == "super_admin":
        raise HTTPException(403, "Cannot purge super_admin")
    cid = u.company_id
    # Files: hard-delete from object storage, then drop the records
    files = await db.attachments.find({"company_id": cid, "user_id": user_id}, {"_id": 0, "storage_path": 1}).to_list(10000)
    storage_deleted = 0
    for f in files:
        if await asyncio.to_thread(delete_object, f.get("storage_path")):
            storage_deleted += 1
    res = {
        "user": (await db.users.delete_one({"id": user_id, "company_id": cid})).deleted_count,
        "tasks": (await db.tasks.delete_many({"company_id": cid, "assigned_to_user_id": user_id})).deleted_count,
        "daily_updates": (await db.daily_updates.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "notifications": (await db.notifications.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "leaves": (await db.leaves.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "audit_log": (await db.audit_log.delete_many({"company_id": cid, "$or": [{"performed_by_user_id": user_id}, {"target_user_id": user_id}]})).deleted_count,
        "attachments": (await db.attachments.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "attachments_storage_deleted": storage_deleted,
    }
    # Remove dangling references to the purged user
    await db.tasks.update_many({"company_id": cid, "shared_with_user_ids": user_id}, {"$pull": {"shared_with_user_ids": user_id}})
    await db.users.update_many({"company_id": cid, "supervisor_id": user_id}, {"$set": {"supervisor_id": None}})
    await db.teams.update_many({"company_id": cid, "supervisor_id": user_id}, {"$set": {"supervisor_id": None}})
    await audit(cid, "gdpr_purge", u.user_id, None, None, None, res, "GDPR right-to-delete")
    return {"ok": True, "purged": res}

# ---------- STARTUP ----------
async def _ensure_indexes():
    specs = [
        (db.users, [("id", 1)], {"unique": True}),
        (db.users, [("email", 1)], {"unique": True}),
        (db.users, [("company_id", 1), ("supervisor_id", 1)], {}),
        (db.users, [("telegram_chat_id", 1)], {"sparse": True}),
        (db.tasks, [("id", 1)], {"unique": True}),
        (db.tasks, [("company_id", 1), ("assigned_to_user_id", 1), ("archived", 1)], {}),
        (db.daily_updates, [("company_id", 1), ("user_id", 1), ("date", 1)], {"unique": True}),
        (db.notifications, [("company_id", 1), ("user_id", 1), ("created_at", -1)], {}),
        (db.audit_log, [("company_id", 1), ("timestamp", -1)], {}),
        (db.leaves, [("company_id", 1), ("user_id", 1)], {}),
        (db.attachments, [("id", 1)], {"unique": True}),
        (db.teams, [("id", 1)], {"unique": True}),
        (db.companies, [("id", 1)], {"unique": True}),
    ]
    for coll, keys, opts in specs:
        try:
            await coll.create_index(keys, **opts)
        except Exception as e:
            # e.g. existing duplicate emails with different case — fix the data, then restart
            log.warning(f"Index {coll.name}{keys} not created: {e}")

async def _startup():
    await _ensure_indexes()
    for hook in STARTUP_HOOKS:
        await hook()
    await asyncio.to_thread(init_storage)
    if not MAKE_WEBHOOK_SECRET:
        log.warning("MAKE_WEBHOOK_SECRET not set — /api/cron/* endpoints are disabled")
    if SCHEDULER_ENABLED:
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            from apscheduler.triggers.cron import CronTrigger
            sched = AsyncIOScheduler(timezone="UTC")
            sched.add_job(_run_digest_for_all_companies, CronTrigger(day_of_week="mon-fri", hour=DIGEST_HOUR_UTC, minute=0), id="daily_digest", replace_existing=True)
            sched.add_job(_run_weekly_pdf_for_all_companies, CronTrigger(day_of_week="fri", hour=DIGEST_HOUR_UTC, minute=5), id="weekly_pdf", replace_existing=True)
            for job, trigger_kwargs, job_id in SCHEDULED_JOBS:
                sched.add_job(job, CronTrigger(**trigger_kwargs), id=job_id, replace_existing=True)
            sched.start()
            log.info(f"Scheduler started: daily digest Mon-Fri {DIGEST_HOUR_UTC}:00 UTC, weekly PDF Fri {DIGEST_HOUR_UTC}:05 UTC")
        except Exception as e:
            log.warning(f"Scheduler failed to start: {e}")
    # Configure Telegram webhook (with secret token) automatically if token + base URL are set
    if TELEGRAM_BOT_TOKEN and PUBLIC_BASE_URL:
        def _set_webhook():
            wh = f"{PUBLIC_BASE_URL}/api/telegram/webhook"
            r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook",
                              json={"url": wh, "secret_token": TELEGRAM_WEBHOOK_SECRET, "allowed_updates": ["message", "edited_message"]},
                              timeout=10)
            return wh, r.status_code, r.text[:200]
        try:
            wh, code, txt = await asyncio.to_thread(_set_webhook)
            if code == 200:
                log.info(f"Telegram webhook set → {wh}")
            else:
                log.warning(f"Telegram setWebhook failed: {txt}")
        except Exception as e:
            log.warning(f"Telegram setWebhook error: {e.__class__.__name__}")

# Jira integration was removed per user request — see git history for the OAuth/sync code.

# ---------- ROUTES: APK DOWNLOAD (temporary, for internal testing) ----------
from fastapi.responses import FileResponse as _FileResponse

APK_PATH = os.environ.get("APK_PATH", str(ROOT_DIR.parent / "android" / "app-release-signed.apk"))

@api.get("/download/apk-status")
async def apk_status():
    """Public — returns whether the APK is currently available for download."""
    if os.path.exists(APK_PATH):
        size = os.path.getsize(APK_PATH)
        mtime = datetime.fromtimestamp(os.path.getmtime(APK_PATH), tz=timezone.utc).isoformat()
        return {"available": True, "size_bytes": size, "size_mb": round(size / 1024 / 1024, 2), "updated_at": mtime}
    return {"available": False}

@api.get("/download/apk")
async def download_apk():
    """Public download endpoint for the Smart WorkLog Android APK.
    Returns 404 if the build artifact hasn't been uploaded yet."""
    if not os.path.exists(APK_PATH):
        raise HTTPException(404, "APK not available yet")
    return _FileResponse(APK_PATH, media_type="application/vnd.android.package-archive", filename="SmartWorkLog.apk")

# Workspace plans, work-logging, Jarvis and the Ultron autopilot — registers its routes on `api`, so load it first.
import importlib  # noqa: E402
importlib.import_module("advanced")
importlib.import_module("billing")
importlib.import_module("seed")
app.include_router(api)
# Auth uses Bearer tokens (not cookies), so credentials are never needed cross-origin.
_cors_origins = [o.strip() for o in os.environ.get('CORS_ORIGINS', '*').split(',') if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
