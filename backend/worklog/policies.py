"""Per-team and per-person policies (roadmap 2.1) and per-person AI allowances (roadmap 2.6).

A policy value is resolved in layers, the most specific winning:
    built-in default  →  company settings  →  team policy  →  person policy
so a company can set an 8-hour day, a field-sales team 9 hours, and one part-timer 4 hours.

Endpoints (HR / Super Admin edit; anyone reads their own effective policy):
    GET   /api/policies                      company settings + every team and person override
    GET   /api/policies/effective[?user_id]  resolved policy (+ where each value came from)
    PATCH /api/policies/team/{team_id}       set or clear (null) team overrides
    PATCH /api/policies/user/{user_id}       set or clear (null) person overrides
"""
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

from plans import DEFAULT_SETTINGS, PLANS, plan_of
from worklog.common import TokenUser, api, audit, current_user, get_company, require_roles, supervised_ids
from worklog.database import db

WORK_MODES = ["office", "remote", "field", "client_site"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LOCATION_MODES = ["off", "optional", "required"]

# Monthly AI requests per person by role (roadmap 2.6). A plan's `ai_monthly_per_person` scales these.
ROLE_AI_DEFAULT = {"super_admin": 1.0, "hr": 1.0, "supervisor": 1.0, "developer": 0.6, "team_member": 0.5,
                   "employee": 0.5}

DEFAULT_POLICY: Dict[str, Any] = {
    **{k: DEFAULT_SETTINGS[k] for k in ("workday_hours", "overload_hours_week", "auto_timer")},
    "work_modes": list(WORK_MODES),          # 2.2 allowed check-in modes
    "location_at_checkin": "optional",       # 2.2 off | optional (asks consent) | required
    "weekly_off": ["sat", "sun"],
    "approver_ids": [],                      # extra approvers for leave and timesheets (besides supervisor / HR)
    "timesheet_approval": False,             # 2.4 managers approve weekly timesheets
    "ai_monthly_allowance": None,            # 2.6 None = role default for the plan
    "holiday_region": "all",                 # 2.5 which holidays apply: "all" or a region / office name
    "late_grace_minutes": 10,                # 4.5 check-in this long after a shift starts still counts as on time
}
# Keys a team / person override may set (company-only settings stay in Workspace settings).
OVERRIDABLE = set(DEFAULT_POLICY)


def _validate(key: str, value: Any) -> Any:
    if value is None:
        return None
    try:
        if key == "workday_hours":
            v = float(value)
            assert 1 <= v <= 16, "between 1 and 16"
            return v
        if key == "overload_hours_week":
            v = float(value)
            assert 10 <= v <= 100, "between 10 and 100"
            return v
        if key in ("auto_timer", "timesheet_approval"):
            assert isinstance(value, bool), "true or false"
            return value
        if key == "work_modes":
            v = [m for m in value if m in WORK_MODES]
            assert v and len(v) == len(value), f"a non-empty list of {WORK_MODES}"
            return v
        if key == "location_at_checkin":
            assert value in LOCATION_MODES, f"one of {LOCATION_MODES}"
            return value
        if key == "weekly_off":
            assert all(d in WEEKDAYS for d in value) and len(value) < 7, f"a list of {WEEKDAYS}"
            return list(dict.fromkeys(value))
        if key == "approver_ids":
            assert isinstance(value, list) and len(value) <= 10, "a list of up to 10 user ids"
            return list(dict.fromkeys(value))
        if key == "late_grace_minutes":
            v = int(value)
            assert 0 <= v <= 120, "between 0 and 120"
            return v
        if key == "holiday_region":
            v = str(value).strip()
            assert 1 <= len(v) <= 60, "1-60 characters"
            return v
        if key == "ai_monthly_allowance":
            v = int(value)
            assert 0 <= v <= 1_000_000, "0 or more"
            return v
    except (AssertionError, TypeError, ValueError) as e:
        raise HTTPException(400, f"{key} must be {e or 'valid'}")
    raise HTTPException(400, f"Unknown policy key: {key}")


async def _check_approvers(company_id: str, ids: List[str]):
    if not ids:
        return
    n = await db.users.count_documents({"company_id": company_id, "id": {"$in": ids}, "active": True,
                                        "role": {"$in": ["super_admin", "hr", "supervisor"]}})
    if n != len(ids):
        raise HTTPException(400, "Approvers must be active Super Admins, HR managers or supervisors of this company")


def role_ai_allowance(plan: str, role: str) -> Optional[int]:
    base = PLANS[plan].get("ai_monthly_per_person")
    if base is None:
        return None
    return int(base * ROLE_AI_DEFAULT.get(role, 0.5))


async def effective(user: dict, company: Optional[dict] = None, with_sources: bool = False) -> Dict[str, Any]:
    """The resolved policy for one person."""
    company = company if company is not None else await get_company(user["company_id"])
    layers = [("default", DEFAULT_POLICY), ("company", (company or {}).get("settings") or {})]
    if user.get("team_id"):
        team = await db.teams.find_one({"id": user["team_id"], "company_id": user["company_id"]}, {"_id": 0, "policy": 1})
        layers.append(("team", (team or {}).get("policy") or {}))
    layers.append(("person", user.get("policy") or {}))
    out: Dict[str, Any] = {}
    src: Dict[str, str] = {}
    for name, layer in layers:
        for k in OVERRIDABLE:
            if layer.get(k) is not None:
                out[k], src[k] = layer[k], name
    if out.get("ai_monthly_allowance") is None:
        out["ai_monthly_allowance"] = role_ai_allowance(plan_of(company), user.get("role", "employee"))
        src["ai_monthly_allowance"] = "role"
    return {"policy": out, "source": src} if with_sources else out


async def effective_for(user_id: str, company_id: str) -> Dict[str, Any]:
    user = await db.users.find_one({"id": user_id, "company_id": company_id}, {"_id": 0, "password_hash": 0})
    return await effective(user) if user else dict(DEFAULT_POLICY)


async def approvers_for(user: dict) -> List[str]:
    """Who may approve this person's leave and timesheets: their supervisor, HR / Super Admins and any
    approvers named in their policy."""
    pol = await effective(user)
    ids = set(pol.get("approver_ids") or [])
    if user.get("supervisor_id"):
        ids.add(user["supervisor_id"])
    async for a in db.users.find({"company_id": user["company_id"], "active": True, "role": {"$in": ["hr", "super_admin"]}},
                                 {"_id": 0, "id": 1}):
        ids.add(a["id"])
    ids.discard(user["id"])
    return sorted(ids)


async def approvee_ids(actor: TokenUser) -> List[str]:
    """People whose leave / timesheets this person may decide: their reports plus anyone whose person or
    team policy names them as an approver."""
    ids = set(await supervised_ids(actor))
    teams = [t["id"] async for t in db.teams.find({"company_id": actor.company_id, "policy.approver_ids": actor.user_id},
                                                  {"_id": 0, "id": 1})]
    q = {"company_id": actor.company_id, "$or": [{"policy.approver_ids": actor.user_id}, {"team_id": {"$in": teams}}]}
    async for x in db.users.find(q, {"_id": 0, "id": 1, "policy": 1}):
        # a person-level approver list replaces the team's, so check the person really resolves to us
        own = (x.get("policy") or {}).get("approver_ids")
        if own is None or actor.user_id in own:
            ids.add(x["id"])
    ids.discard(actor.user_id)
    return sorted(ids)


async def can_approve(actor: TokenUser, subject_user_id: str) -> bool:
    if actor.user_id == subject_user_id:
        return False
    if actor.role in ("hr", "super_admin"):
        return True
    subject = await db.users.find_one({"id": subject_user_id, "company_id": actor.company_id}, {"_id": 0, "password_hash": 0})
    return bool(subject) and actor.user_id in await approvers_for(subject)


# ---------- AI allowance (2.6) ----------
def _month() -> str:
    return date.today().strftime("%Y-%m")


async def ai_used_this_month(user_id: str) -> int:
    row = await db.ai_usage_person.find_one({"user_id": user_id, "month": _month()}, {"_id": 0, "count": 1})
    return int((row or {}).get("count", 0))


# async fn(company_id, user_id, n) -> bool: cover n AI requests beyond the allowance (True = covered)
AI_OVERAGE_HOOKS: list = []


async def consume_person_allowance(company_id: str, user_id: str, n: int = 1):
    user = await db.users.find_one({"id": user_id, "company_id": company_id}, {"_id": 0, "password_hash": 0})
    if not user:
        return
    limit = (await effective(user)).get("ai_monthly_allowance")
    used = await ai_used_this_month(user_id)
    over = limit is not None and used + n > limit
    for hook in AI_OVERAGE_HOOKS if over else ():
        if await hook(company_id, user_id, n):  # e.g. AI credits from the perks ledger (roadmap 4.1)
            over = False
            break
    if over:
        raise HTTPException(429, f"You have used your monthly AI allowance ({limit} requests). "
                                 "It resets on the 1st; ask HR if you need more.")
    await db.ai_usage_person.update_one({"company_id": company_id, "user_id": user_id, "month": _month()},
                                        {"$inc": {"count": n}}, upsert=True)


# ---------- endpoints ----------
class PolicyIn(BaseModel):
    workday_hours: Optional[float] = None
    overload_hours_week: Optional[float] = None
    auto_timer: Optional[bool] = None
    work_modes: Optional[List[str]] = None
    location_at_checkin: Optional[str] = None
    weekly_off: Optional[List[str]] = None
    approver_ids: Optional[List[str]] = None
    timesheet_approval: Optional[bool] = None
    ai_monthly_allowance: Optional[int] = None
    holiday_region: Optional[str] = None
    late_grace_minutes: Optional[int] = None
    clear: List[str] = []   # keys to remove from this override (fall back to the next layer)


async def _apply_override(collection, doc_id: str, body: PolicyIn, u: TokenUser, is_person: bool) -> dict:
    data = body.model_dump(exclude_unset=True)
    clear = set(data.pop("clear", []) or [])
    unknown = clear - OVERRIDABLE
    if unknown:
        raise HTTPException(400, f"Unknown policy keys: {sorted(unknown)}")
    doc = await collection.find_one({"id": doc_id, "company_id": u.company_id}, {"_id": 0, "policy": 1})
    if doc is None:
        raise HTTPException(404, "Not found")
    pol = dict(doc.get("policy") or {})
    for k, v in data.items():
        if v is None:
            continue
        pol[k] = _validate(k, v)
    for k in clear:
        pol.pop(k, None)
    await _check_approvers(u.company_id, pol.get("approver_ids") or [])
    await collection.update_one({"id": doc_id}, {"$set": {"policy": pol}})
    await audit(u.company_id, "policy_changed", u.user_id, doc_id if is_person else None, None,
                     doc.get("policy") or {}, pol)
    return pol


@api.get("/policies")
async def list_policies(u: TokenUser = Depends(require_roles("super_admin", "hr", "supervisor"))):
    company = await get_company(u.company_id)
    teams = await db.teams.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1, "policy": 1}).to_list(500)
    q: Dict[str, Any] = {"company_id": u.company_id, "policy": {"$exists": True, "$ne": {}}}
    if u.role == "supervisor":
        q["id"] = {"$in": list(await supervised_ids(u))}
    people = await db.users.find(q, {"_id": 0, "id": 1, "name": 1, "team_id": 1, "policy": 1}).to_list(2000)
    return {"defaults": DEFAULT_POLICY, "company": {k: v for k, v in ((company or {}).get("settings") or {}).items() if k in OVERRIDABLE},
            "teams": teams, "people": people, "work_modes": WORK_MODES, "location_modes": LOCATION_MODES,
            "weekdays": WEEKDAYS}


@api.get("/policies/effective")
async def get_effective(user_id: Optional[str] = None, u: TokenUser = Depends(current_user)):
    uid = user_id or u.user_id
    if uid != u.user_id:
        if u.role not in ("super_admin", "hr") and uid not in await supervised_ids(u):
            raise HTTPException(403, "You can only see your own policy or your reports'")
    user = await db.users.find_one({"id": uid, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(404, "User not found")
    res = await effective(user, with_sources=True)
    res["ai_used_this_month"] = await ai_used_this_month(uid)
    res["approvers"] = await approvers_for(user)
    return res


@api.patch("/policies/team/{team_id}")
async def set_team_policy(team_id: str, body: PolicyIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    return await _apply_override(db.teams, team_id, body, u, is_person=False)


@api.patch("/policies/user/{user_id}")
async def set_user_policy(user_id: str, body: PolicyIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    return await _apply_override(db.users, user_id, body, u, is_person=True)
