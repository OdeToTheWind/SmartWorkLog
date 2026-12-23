"""Smart WorkLog — advanced features.

* Workspace plans (Solo → Team → Business → Enterprise), settings, usage, audit export, data retention
* Work-logging: timers, manual entries, auto-timer on "In progress", timesheets + CSV, AI-drafted daily log
* Jarvis: an AI assistant (web chat + voice, Telegram) with role-scoped tools
* Ultron autopilot: scans the workspace for risks and proposes actions

Safety model ("suggest, human confirms"): AI never writes directly. Every change Jarvis or the
autopilot wants to make is stored as a *proposed action*; it runs only when an allowed person approves it,
and then with that person's own permissions (the same checks as the normal API).

Imported at the bottom of server.py, after the core routes and helpers exist.
"""
import asyncio
import csv
import io
import json
import re
from datetime import datetime, timedelta, timezone, date
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import server as core
from worklog import policies
from plans import PLANS, PLAN_ORDER, FEATURES, plan_of, has_feature, settings_of, public_plan, billing_enabled

api = core.api
TokenUser = core.TokenUser
current_user = core.current_user
log = core.log


class _DB:
    """Always resolve `core.db` at call time (tests swap the database)."""
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()

MANAGER_ROLES = ("super_admin", "hr", "supervisor")
AI_MODEL = "gemini-2.5-flash"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_day(s: Optional[str], field: str = "date") -> date:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        raise HTTPException(400, f"{field} must be YYYY-MM-DD")


def token_user_of(doc: dict) -> TokenUser:
    return TokenUser(user_id=doc["id"], company_id=doc["company_id"], role=doc["role"], team_id=doc.get("team_id"),
                     supervisor_id=doc.get("supervisor_id"), name=doc["name"], email=doc["email"])


async def can_manage_user(u: TokenUser, target_id: str) -> bool:
    """Manager-level control over another person in the same company (callers check the company)."""
    if u.role in ("super_admin", "hr"):
        return True
    if u.role == "supervisor":
        return target_id in await core.supervised_ids(u)
    return False


# =====================================================================================
# WORKSPACE (plans, settings, usage, exports, retention)
# =====================================================================================
async def _ai_used_today(company_id: str) -> int:
    row = await db.ai_usage.find_one({"company_id": company_id, "date": core.today_utc().isoformat()}, {"_id": 0})
    return int((row or {}).get("count", 0))


async def consume_ai_quota(company_id: str, n: int = 1, user_id: Optional[str] = None):
    """Company daily cap (plan) and, when a person is known, their monthly allowance (worklog/policies.py)."""
    company = await core.get_company(company_id)
    limit = PLANS[plan_of(company)]["ai_daily"]
    if limit is not None and await _ai_used_today(company_id) + n > limit:
        raise HTTPException(429, f"Daily AI limit of your plan ({limit} requests) reached. It resets at 00:00 UTC.")
    if user_id:
        await policies.consume_person_allowance(company_id, user_id, n)
    await db.ai_usage.update_one({"company_id": company_id, "date": core.today_utc().isoformat()},
                                 {"$inc": {"count": n}}, upsert=True)


@api.get("/workspace")
async def get_workspace(u: TokenUser = Depends(current_user)):
    company = await core.get_company(u.company_id)
    key = plan_of(company)
    users = await db.users.count_documents({"company_id": u.company_id, "active": True})
    return {
        "company": {"id": company.get("id"), "name": company.get("name"), "plan": key},
        # add-ons a company bought count as features of its plan here, so the app shows them
        "plan": {**public_plan(key), "features": [f for f in FEATURES if has_feature(company, f)]},
        "addons": company.get("addons") or [],
        "partner": bool((company.get("partner") or {}).get("enabled")),
        "brand": await core.brand_of(u.company_id),
        "settings": settings_of(company),
        "usage": {"active_users": users, "ai_requests_today": await _ai_used_today(u.company_id)},
        "plans": [public_plan(k) for k in PLAN_ORDER],
        "feature_labels": FEATURES,
        "ai_enabled": bool(core.GEMINI_API_KEY),
    }


class PlanIn(BaseModel):
    plan: str


@api.patch("/workspace/plan")
async def change_plan(body: PlanIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    if body.plan not in PLANS:
        raise HTTPException(400, f"Unknown plan; use one of {PLAN_ORDER}")
    if billing_enabled() and body.plan != "solo":
        # Paid plans change only after payment (billing webhooks); Enterprise is set up by the vendor.
        raise HTTPException(409, "Upgrades go through checkout in Workspace → Billing")
    if billing_enabled() and ((await core.get_company(u.company_id)).get("billing") or {}).get("status") in ("active", "past_due"):
        raise HTTPException(409, "Cancel the current subscription before moving to the free Solo plan")
    limit = PLANS[body.plan]["max_users"]
    users = await db.users.count_documents({"company_id": u.company_id, "active": True})
    if limit is not None and users > limit:
        raise HTTPException(400, f"{PLANS[body.plan]['label']} allows {limit} active user(s); you have {users}. Deactivate people first.")
    company = await core.get_company(u.company_id)
    await db.companies.update_one({"id": u.company_id}, {"$set": {"plan": body.plan}})
    await core.audit(u.company_id, "plan_changed", u.user_id, None, None, {"plan": plan_of(company)}, {"plan": body.plan})
    return await get_workspace(u)


class SettingsIn(BaseModel):
    auto_timer: Optional[bool] = None
    autopilot_enabled: Optional[bool] = None
    workday_hours: Optional[float] = None
    overload_hours_week: Optional[float] = None
    retention_days: Optional[int] = None
    clear_retention: bool = False


@api.patch("/workspace/settings")
async def update_settings(body: SettingsIn, u: TokenUser = Depends(core.require_roles("super_admin", "hr"))):
    company = await core.get_company(u.company_id)
    cur = settings_of(company)
    new = dict(cur)
    for k in ("auto_timer", "autopilot_enabled"):
        if getattr(body, k) is not None:
            new[k] = getattr(body, k)
    if body.workday_hours is not None:
        if not 1 <= body.workday_hours <= 16:
            raise HTTPException(400, "workday_hours must be between 1 and 16")
        new["workday_hours"] = body.workday_hours
    if body.overload_hours_week is not None:
        if not 10 <= body.overload_hours_week <= 100:
            raise HTTPException(400, "overload_hours_week must be between 10 and 100")
        new["overload_hours_week"] = body.overload_hours_week
    if body.retention_days is not None or body.clear_retention:
        if not has_feature(company, "data_retention"):
            raise HTTPException(402, "Data retention policies are an Enterprise feature")
        if body.clear_retention:
            new["retention_days"] = None
        elif body.retention_days < 30:
            raise HTTPException(400, "retention_days must be at least 30")
        else:
            new["retention_days"] = body.retention_days
    await db.companies.update_one({"id": u.company_id}, {"$set": {"settings": new}})
    await core.audit(u.company_id, "workspace_settings_changed", u.user_id, None, None, cur, new)
    return {"settings": new}


@api.get("/workspace/audit-export.csv")
async def export_audit(u: TokenUser = Depends(core.require_roles("super_admin", "hr")),
                       _f: TokenUser = Depends(core.require_feature("audit_export"))):
    rows = await db.audit_log.find({"company_id": u.company_id}, {"_id": 0}).sort("timestamp", -1).to_list(100000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["timestamp", "action", "performed_by", "target_user", "task_id", "old_value", "new_value", "reason"])
    for r in rows:
        w.writerow([r.get("timestamp"), r.get("action_type"), r.get("performed_by_user_id"), r.get("target_user_id"),
                    r.get("task_id"), _csv_safe(json.dumps(r.get("old_value"), default=str)),
                    _csv_safe(json.dumps(r.get("new_value"), default=str)), _csv_safe(r.get("reason") or "")])
    await core.audit(u.company_id, "audit_exported", u.user_id, None, None, None, {"rows": len(rows)})
    return _csv_response(buf.getvalue(), "audit-log.csv")


def _csv_safe(v: Any) -> str:
    """Neutralise spreadsheet formula injection (=, +, -, @ at the start of a cell)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv_response(text: str, filename: str) -> StreamingResponse:
    return StreamingResponse(iter([text]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


async def apply_retention_all() -> List[dict]:
    """Enterprise data-retention: drop old personal data (never tasks or the audit log)."""
    out = []
    async for c in db.companies.find({"settings.retention_days": {"$ne": None}}, {"_id": 0}):
        days = settings_of(c).get("retention_days")
        if not days or not has_feature(c, "data_retention"):
            continue
        cutoff_dt = _now() - timedelta(days=int(days))
        cutoff_iso, cutoff_day = cutoff_dt.isoformat(), cutoff_dt.date().isoformat()
        cid = c["id"]
        res = {
            "daily_updates": (await db.daily_updates.delete_many({"company_id": cid, "date": {"$lt": cutoff_day}})).deleted_count,
            "notifications": (await db.notifications.delete_many({"company_id": cid, "created_at": {"$lt": cutoff_iso}})).deleted_count,
            "time_entries": (await db.time_entries.delete_many({"company_id": cid, "date": {"$lt": cutoff_day}})).deleted_count,
            "ai_actions": (await db.ai_actions.delete_many({"company_id": cid, "status": {"$ne": "pending"}, "created_at": {"$lt": cutoff_iso}})).deleted_count,
            "insights": (await db.autopilot_insights.delete_many({"company_id": cid, "status": {"$ne": "open"}, "updated_at": {"$lt": cutoff_iso}})).deleted_count,
        }
        out.append({"company_id": cid, **res})
    return out


# =====================================================================================
# WORK-LOGGING (timers, entries, timesheets, AI work log)
# =====================================================================================
MAX_ENTRY_MIN = 12 * 60


class TimerStartIn(BaseModel):
    task_id: Optional[str] = None
    note: Optional[str] = None
    project_id: Optional[str] = None
    billable: Optional[bool] = None


class TimerStopIn(BaseModel):
    note: Optional[str] = None


class ManualEntryIn(BaseModel):
    id: Optional[str] = None          # device-generated id (offline sync): sending it twice never duplicates
    task_id: Optional[str] = None
    date: str
    minutes: float
    note: Optional[str] = None
    project_id: Optional[str] = None
    billable: Optional[bool] = None


_CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

# async fn(u: TokenUser, doc: dict, extra: dict) — may enrich a new time entry (project, billable) or refuse it
# (e.g. the week's timesheet is approved). extra = {"project_id", "billable"} from the request. See projects.py.
TIME_ENTRY_HOOKS: List[Any] = []
# async fn(u: TokenUser, entry: dict) — may refuse deleting an entry
TIME_DELETE_HOOKS: List[Any] = []


async def _require_worklog(u: TokenUser):
    if not has_feature(await core.get_company(u.company_id), "worklog"):
        raise HTTPException(402, "Work-logging is not included in your plan")


async def _check_task_for_log(u: TokenUser, task_id: Optional[str]) -> Optional[dict]:
    if not task_id:
        return None
    t = await db.tasks.find_one({"id": task_id, "company_id": u.company_id}, {"_id": 0})
    if not t or not await core.can_view_task(u, t):
        raise HTTPException(404, "Task not found")
    return t


async def _running(user_id: str) -> Optional[dict]:
    return await db.time_entries.find_one({"user_id": user_id, "ended_at": None}, {"_id": 0})


async def _stop_entry(entry: dict, note: Optional[str] = None, reason: str = "stopped") -> dict:
    start = _parse_dt(entry["started_at"]) or _now()
    minutes = max(0.0, (_now() - start).total_seconds() / 60.0)
    capped = False
    if minutes > MAX_ENTRY_MIN:
        # Forgotten timer: cap at one workday instead of logging e.g. a whole weekend
        minutes, capped = float((await policies.effective_for(entry["user_id"], entry["company_id"]))["workday_hours"]) * 60, True
    upd = {"ended_at": core.now_iso(), "minutes": round(minutes, 1), "capped": capped, "stop_reason": reason}
    if note:
        upd["note"] = note
    await db.time_entries.update_one({"id": entry["id"]}, {"$set": upd})
    return {**entry, **upd}


async def _start_entry(u: TokenUser, task: Optional[dict], note: Optional[str], source: str,
                       project_id: Optional[str] = None, billable: Optional[bool] = None) -> dict:
    doc = {"id": core.gen_id(), "company_id": u.company_id, "user_id": u.user_id,
           "task_id": task["id"] if task else None, "task_title": task["title"] if task else None,
           "started_at": core.now_iso(), "ended_at": None, "minutes": None, "date": core.today_utc().isoformat(),
           "note": note, "source": source, "created_at": core.now_iso()}
    for hook in TIME_ENTRY_HOOKS:
        await hook(u, doc, {"project_id": project_id, "billable": billable, "task": task})
    running = await _running(u.user_id)
    if running:
        await _stop_entry(running, reason="switched")
    await db.time_entries.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.post("/time/start")
async def timer_start(body: TimerStartIn, u: TokenUser = Depends(current_user)):
    await _require_worklog(u)
    task = await _check_task_for_log(u, body.task_id)
    return await _start_entry(u, task, body.note, "timer", body.project_id, body.billable)


@api.post("/time/stop")
async def timer_stop(body: TimerStopIn, u: TokenUser = Depends(current_user)):
    running = await _running(u.user_id)
    if not running:
        raise HTTPException(400, "No timer is running")
    return await _stop_entry(running, body.note)


@api.get("/time/running")
async def timer_running(u: TokenUser = Depends(current_user)):
    return {"running": await _running(u.user_id)}


@api.post("/time/entries")
async def manual_entry(body: ManualEntryIn, u: TokenUser = Depends(current_user)):
    await _require_worklog(u)
    return await _create_manual_entry(u, body)


async def _create_manual_entry(u: TokenUser, body: ManualEntryIn, source: str = "manual") -> dict:
    d = _parse_day(body.date)
    if d > core.today_utc():
        raise HTTPException(400, "Cannot log time in the future")
    if not 1 <= body.minutes <= MAX_ENTRY_MIN:
        raise HTTPException(400, f"minutes must be between 1 and {MAX_ENTRY_MIN}")
    if body.id is not None:
        if not _CLIENT_ID.match(body.id):
            raise HTTPException(400, "id must be 8-64 letters, digits, - or _")
        existing = await db.time_entries.find_one({"id": body.id}, {"_id": 0})
        if existing:
            if existing["user_id"] != u.user_id:
                raise HTTPException(409, "This id is already used")
            return {**existing, "duplicate": True}  # same entry synced twice
    task = await _check_task_for_log(u, body.task_id)
    doc = {"id": body.id or core.gen_id(), "company_id": u.company_id, "user_id": u.user_id,
           "task_id": task["id"] if task else None, "task_title": task["title"] if task else None,
           "started_at": None, "ended_at": core.now_iso(), "minutes": round(float(body.minutes), 1),
           "date": d.isoformat(), "note": body.note, "source": source, "created_at": core.now_iso()}
    for hook in TIME_ENTRY_HOOKS:
        await hook(u, doc, {"project_id": body.project_id, "billable": body.billable, "task": task})
    try:
        await db.time_entries.insert_one(doc)
    except Exception as e:  # unique index on id: a parallel sync of the same entry won the race
        if body.id and "duplicate" in str(e).lower():
            return {**(await db.time_entries.find_one({"id": body.id}, {"_id": 0})), "duplicate": True}
        raise
    doc.pop("_id", None)
    return doc


async def _scoped_user_ids(u: TokenUser, user_id: Optional[str], all_people: bool) -> List[str]:
    """Whose time can the caller read? Self always; managers their scope if the plan has team timesheets."""
    if not user_id and not all_people:
        return [u.user_id]
    if user_id == u.user_id:
        return [u.user_id]
    if u.role not in MANAGER_ROLES:
        raise HTTPException(403, "You can only view your own time")
    if not has_feature(await core.get_company(u.company_id), "team_timesheets"):
        raise HTTPException(402, "Team timesheets are not included in your plan")
    if u.role == "supervisor":
        scope = await core.supervised_ids(u) + [u.user_id]
    else:
        scope = [x["id"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1}).to_list(100000)]
    if user_id:
        if user_id not in scope:
            raise HTTPException(403, "Not in your scope")
        return [user_id]
    return scope


@api.get("/time/entries")
async def list_entries(u: TokenUser = Depends(current_user), start: Optional[str] = None, end: Optional[str] = None,
                       user_id: Optional[str] = None, all_people: bool = False):
    ids = await _scoped_user_ids(u, user_id, all_people)
    s = _parse_day(start, "start") if start else core.today_utc() - timedelta(days=6)
    e = _parse_day(end, "end") if end else core.today_utc()
    q = {"company_id": u.company_id, "user_id": {"$in": ids}, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}
    return await db.time_entries.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)


@api.delete("/time/entries/{entry_id}")
async def delete_entry(entry_id: str, u: TokenUser = Depends(current_user)):
    e = await db.time_entries.find_one({"id": entry_id, "company_id": u.company_id}, {"_id": 0})
    if not e:
        raise HTTPException(404, "Entry not found")
    if e["user_id"] != u.user_id and not await can_manage_user(u, e["user_id"]):
        raise HTTPException(403, "Not allowed")
    for hook in TIME_DELETE_HOOKS:
        await hook(u, e)
    await db.time_entries.delete_one({"id": entry_id})
    if e["user_id"] != u.user_id:
        await core.audit(u.company_id, "time_entry_deleted", u.user_id, e["user_id"], e.get("task_id"), e, None)
    return {"ok": True}


def _week_bounds(week_start: Optional[str]) -> List[date]:
    d = _parse_day(week_start, "week_start") if week_start else core.today_utc()
    monday = d - timedelta(days=d.weekday())
    return [monday + timedelta(days=i) for i in range(7)]


async def _timesheet(company_id: str, user_ids: List[str], days: List[date]) -> dict:
    entries = await db.time_entries.find({"company_id": company_id, "user_id": {"$in": user_ids},
                                          "date": {"$gte": days[0].isoformat(), "$lte": days[-1].isoformat()}},
                                         {"_id": 0}).to_list(20000)
    keys = [d.isoformat() for d in days]
    rows: Dict[str, dict] = {}
    for e in entries:
        mins = e.get("minutes")
        if mins is None:  # running timer counts up to now
            st = _parse_dt(e.get("started_at"))
            mins = min(MAX_ENTRY_MIN, (_now() - st).total_seconds() / 60.0) if st else 0
        k = (e.get("task_id") or "__none__", e.get("project_id") or "")
        r = rows.setdefault(k, {"task_id": e.get("task_id"), "title": e.get("task_title") or "Untracked / general",
                                "project_id": e.get("project_id"), "project_name": e.get("project_name"),
                                "minutes_by_day": {d: 0.0 for d in keys}, "total": 0.0, "billable_minutes": 0.0})
        if e["date"] in r["minutes_by_day"]:
            r["minutes_by_day"][e["date"]] += mins
            r["total"] += mins
            if e.get("billable"):
                r["billable_minutes"] += mins
    out_rows = []
    totals = {d: 0.0 for d in keys}
    for r in sorted(rows.values(), key=lambda x: -x["total"]):
        r["minutes_by_day"] = {d: round(v, 1) for d, v in r["minutes_by_day"].items()}
        r["total"] = round(r["total"], 1)
        r["billable_minutes"] = round(r["billable_minutes"], 1)
        for d, v in r["minutes_by_day"].items():
            totals[d] += v
        out_rows.append(r)
    return {"days": keys, "rows": out_rows, "totals_by_day": {d: round(v, 1) for d, v in totals.items()},
            "total_minutes": round(sum(totals.values()), 1),
            "billable_minutes": round(sum(r["billable_minutes"] for r in out_rows), 1)}


@api.get("/time/timesheet")
async def timesheet(u: TokenUser = Depends(current_user), week_start: Optional[str] = None, user_id: Optional[str] = None):
    ids = await _scoped_user_ids(u, user_id, False)
    return {"user_id": ids[0], **(await _timesheet(u.company_id, ids, _week_bounds(week_start)))}


@api.get("/time/export.csv")
async def export_time(u: TokenUser = Depends(current_user), start: Optional[str] = None, end: Optional[str] = None,
                      user_id: Optional[str] = None, all_people: bool = False):
    if not has_feature(await core.get_company(u.company_id), "timesheet_export"):
        raise HTTPException(402, "Timesheet export is not included in your plan")
    entries = await list_entries(u, start, end, user_id, all_people)
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "person", "client", "project", "task", "billable", "minutes", "hours", "source", "note"])
    for e in sorted(entries, key=lambda x: (x["date"], names.get(x["user_id"], ""))):
        m = e.get("minutes") or 0
        w.writerow([e["date"], _csv_safe(names.get(e["user_id"], e["user_id"])), _csv_safe(e.get("client_name") or ""),
                    _csv_safe(e.get("project_name") or ""), _csv_safe(e.get("task_title") or ""),
                    "yes" if e.get("billable") else "no", m, round(m / 60, 2), e.get("source"), _csv_safe(e.get("note") or "")])
    return _csv_response(buf.getvalue(), "timesheet.csv")


async def _auto_timer_hook(task_before: dict, updates: dict, actor: TokenUser):
    """Auto-logging: moving your own task to In progress starts its timer; finishing/blocking it stops it."""
    new_status = updates.get("status")
    if not new_status or new_status == task_before.get("status"):
        return
    company = await core.get_company(actor.company_id)
    if not has_feature(company, "worklog"):
        return
    running = await _running(actor.user_id)
    if new_status == "in_progress":
        if (await policies.effective_for(actor.user_id, actor.company_id))["auto_timer"] \
                and task_before.get("assigned_to_user_id") == actor.user_id \
                and not (running and running.get("task_id") == task_before["id"]):
            await _start_entry(actor, task_before, None, "auto")
    elif running and running.get("task_id") == task_before["id"]:
        await _stop_entry(running, reason=f"task {new_status}")


core.TASK_UPDATE_HOOKS.append(_auto_timer_hook)


async def _activity(u: TokenUser, day: date) -> dict:
    d = day.isoformat()
    entries = await db.time_entries.find({"company_id": u.company_id, "user_id": u.user_id, "date": d}, {"_id": 0}).to_list(500)
    events = await db.audit_log.find({"company_id": u.company_id, "performed_by_user_id": u.user_id,
                                      "timestamp": {"$gte": d, "$lt": (day + timedelta(days=1)).isoformat()}},
                                     {"_id": 0}).to_list(500)
    titles: Dict[str, str] = {}
    for tid in {e.get("task_id") for e in events if e.get("task_id")}:
        t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0, "title": 1})
        if t:
            titles[tid] = t["title"]
    upd = await db.daily_updates.find_one({"company_id": u.company_id, "user_id": u.user_id, "date": d}, {"_id": 0})
    task_events = []
    for e in events:
        nv = e.get("new_value") if isinstance(e.get("new_value"), dict) else {}
        task_events.append({"time": e["timestamp"], "action": e["action_type"], "task_id": e.get("task_id"),
                            "task_title": titles.get(e.get("task_id")),
                            "detail": {k: nv[k] for k in ("status", "priority", "title") if k in nv}})
    minutes = sum((x.get("minutes") or 0) for x in entries)
    return {"date": d, "time_entries": entries, "task_events": task_events, "daily_update": upd,
            "minutes_logged": round(minutes, 1)}


@api.get("/worklog/activity")
async def worklog_activity(u: TokenUser = Depends(current_user), day: Optional[str] = Query(None, alias="date")):
    return await _activity(u, _parse_day(day) if day else core.today_utc())


class DraftIn(BaseModel):
    date: Optional[str] = None


def _template_worklog(act: dict) -> str:
    lines = []
    by_task: Dict[str, float] = {}
    for e in act["time_entries"]:
        by_task[e.get("task_title") or "General work"] = by_task.get(e.get("task_title") or "General work", 0) + (e.get("minutes") or 0)
    for title, m in sorted(by_task.items(), key=lambda x: -x[1]):
        lines.append(f"- {title}: {m / 60:.1f}h")
    done = sorted({e["task_title"] for e in act["task_events"] if e["detail"].get("status") == "done" and e["task_title"]})
    started = sorted({e["task_title"] for e in act["task_events"] if e["detail"].get("status") == "in_progress" and e["task_title"]})
    out = [f"Work log for {act['date']} — {act['minutes_logged'] / 60:.1f}h tracked."]
    if lines:
        out.append("Time spent:\n" + "\n".join(lines))
    if done:
        out.append("Completed: " + ", ".join(done) + ".")
    if started:
        out.append("Started: " + ", ".join(started) + ".")
    if len(out) == 1:
        out.append("No tracked activity yet — add what you worked on.")
    return "\n".join(out)


@api.post("/worklog/draft")
async def worklog_draft(body: DraftIn, u: TokenUser = Depends(current_user)):
    """AI writes a draft of today's log from tracked activity. Nothing is saved: the user edits it and
    submits it as their daily update (human confirms)."""
    await _require_worklog(u)
    act = await _activity(u, _parse_day(body.date) if body.date else core.today_utc())
    template = _template_worklog(act)
    draft, ai = template, False
    if core.GEMINI_API_KEY and (act["time_entries"] or act["task_events"]):
        await consume_ai_quota(u.company_id, user_id=u.user_id)
        facts = json.dumps({"time_entries": [{k: e.get(k) for k in ("task_title", "minutes", "note")} for e in act["time_entries"]],
                            "task_events": act["task_events"]}, default=str)[:6000]
        text = await asyncio.to_thread(core._gemini_call,
                                       "You write a concise first-person daily work log (4-7 short lines) from tracked activity. "
                                       "Mention what was done, time spent, and anything still open. Do not invent work that is not in the data.",
                                       facts)
        if text:
            draft, ai = text, True
    return {"draft": draft, "ai": ai, "minutes_logged": act["minutes_logged"], "activity": act}


# =====================================================================================
# PROPOSED ACTIONS (shared by Jarvis and the autopilot)
# =====================================================================================
ACTION_TTL_DAYS = 7


async def propose(u_or_company: Any, type_: str, params: dict, summary: str, *, source: str,
                  approver_ids: List[str], created_by: Optional[str], target_user_id: Optional[str] = None,
                  dedupe_key: Optional[str] = None) -> dict:
    company_id = u_or_company.company_id if isinstance(u_or_company, TokenUser) else u_or_company
    if dedupe_key:
        existing = await db.ai_actions.find_one({"company_id": company_id, "dedupe_key": dedupe_key, "status": "pending"}, {"_id": 0})
        if existing:
            return existing
    doc = {"id": core.gen_id(), "company_id": company_id, "source": source, "type": type_, "params": params,
           "summary": summary, "status": "pending", "created_by": created_by, "approver_ids": sorted(set(approver_ids)),
           "target_user_id": target_user_id, "dedupe_key": dedupe_key, "created_at": core.now_iso(),
           "expires_at": (_now() + timedelta(days=ACTION_TTL_DAYS)).isoformat(), "result": None}
    await db.ai_actions.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def _do_reassign(approver: TokenUser, task_id: str, to_user_id: str, reason: str) -> dict:
    t = await db.tasks.find_one({"id": task_id, "company_id": approver.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Task not found")
    if not await core.can_manage_task(approver, t):
        raise HTTPException(403, "You cannot reassign this task")
    target = await db.users.find_one({"id": to_user_id, "company_id": approver.company_id, "active": True}, {"_id": 0})
    if not target:
        raise HTTPException(404, "New assignee not found")
    if approver.role == "supervisor" and to_user_id not in await core.supervised_ids(approver) + [approver.user_id]:
        raise HTTPException(403, "You can only reassign to your own reports")
    await db.tasks.update_one({"id": task_id}, {"$set": {"assigned_to_user_id": to_user_id, "team_id": target.get("team_id"),
                                                          "acknowledged_at": None, "updated_at": core.now_iso()}})
    await core.audit(approver.company_id, "task_reassigned", approver.user_id, to_user_id, task_id,
                     {"assigned_to_user_id": t["assigned_to_user_id"]}, {"assigned_to_user_id": to_user_id}, reason)
    await core.notify(approver.company_id, to_user_id, "task_assigned", f"Task '{t['title']}' was reassigned to you by {approver.name}", task_id)
    await core.notify(approver.company_id, t["assigned_to_user_id"], "task_updated", f"Task '{t['title']}' was moved to {target['name']}", task_id)
    return {"task_id": task_id, "assigned_to": target["name"]}


async def _do_nudge(approver: TokenUser, to_user_id: str, message: str, task_id: Optional[str]) -> dict:
    target = await db.users.find_one({"id": to_user_id, "company_id": approver.company_id, "active": True}, {"_id": 0, "password_hash": 0})
    if not target:
        raise HTTPException(404, "Person not found")
    allowed = to_user_id == approver.user_id or approver.role in ("super_admin", "hr") \
        or (approver.role == "supervisor" and to_user_id in await core.supervised_ids(approver)) \
        or (approver.team_id and target.get("team_id") == approver.team_id)
    if not allowed:
        raise HTTPException(403, "You can only nudge yourself, your team or your reports")
    text = f"🔔 {message} — from {approver.name}"
    await core.notify(approver.company_id, to_user_id, "nudge", text, task_id)
    chat = core._tg_chat_id_of(target)
    if chat:
        await core.tg_send_async(chat, text)
    return {"nudged": target["name"]}


async def execute_action(action: dict, approver: TokenUser) -> dict:
    p = action["params"]
    t = action["type"]
    creator_only = {"log_time", "request_leave"}
    if t in creator_only and approver.user_id != action.get("created_by"):
        raise HTTPException(403, "Only the person who asked can approve this")
    if t == "create_task":
        doc = await core.create_task(core.TaskIn(title=p["title"], description=p.get("description") or "",
                                                 assigned_to_user_id=p["assignee_id"], priority=p.get("priority") or "medium",
                                                 due_date=p.get("due_date"), type=p.get("type") or "general"), approver)
        return {"task_id": doc["id"], "title": doc["title"]}
    if t == "update_task_status":
        doc = await core.update_task(p["task_id"], core.TaskUpdateIn(status=p["status"]), approver)
        return {"task_id": p["task_id"], "status": doc["status"]}
    if t == "change_priority":
        await core.change_priority(p["task_id"], core.PriorityChangeIn(new_priority=p["new_priority"], reason=p["reason"]), approver)
        return {"task_id": p["task_id"], "priority": p["new_priority"]}
    if t == "reassign_task":
        return await _do_reassign(approver, p["task_id"], p["to_user_id"], p.get("reason") or "Suggested by autopilot")
    if t == "log_time":
        e = await _create_manual_entry(approver, ManualEntryIn(task_id=p.get("task_id"), date=p["date"], minutes=p["minutes"], note=p.get("note")), "jarvis")
        return {"entry_id": e["id"], "minutes": e["minutes"]}
    if t == "request_leave":
        lv = await core.request_leave(core.LeaveIn(start_date=p["start_date"], end_date=p["end_date"],
                                                   leave_type=p.get("leave_type") or "annual", reason=p.get("reason")), approver)
        return {"leave_id": lv["id"]}
    if t == "send_nudge":
        return await _do_nudge(approver, p["to_user_id"], p["message"], p.get("task_id"))
    raise HTTPException(400, f"Unknown action type {t}")


async def _actions_for(u: TokenUser, status: str = "pending", limit: int = 100) -> List[dict]:
    q = {"company_id": u.company_id, "approver_ids": u.user_id}
    if status != "all":
        q["status"] = status
    rows = await db.ai_actions.find(q, {"_id": 0}).sort("created_at", -1).to_list(limit)
    now = core.now_iso()
    for r in rows:
        if r["status"] == "pending" and r.get("expires_at") and r["expires_at"] < now:
            r["status"] = "expired"
            await db.ai_actions.update_one({"id": r["id"], "status": "pending"}, {"$set": {"status": "expired"}})
    return [r for r in rows if status == "all" or r["status"] == status]


@api.get("/ai/actions")
async def list_actions(u: TokenUser = Depends(current_user), status: str = "pending"):
    if status not in ("pending", "done", "failed", "rejected", "expired", "all"):
        raise HTTPException(400, "Invalid status")
    return await _actions_for(u, status)


async def decide_action(action_id: str, u: TokenUser, approve: bool) -> dict:
    a = await db.ai_actions.find_one({"id": action_id, "company_id": u.company_id}, {"_id": 0})
    if not a or u.user_id not in a.get("approver_ids", []):
        raise HTTPException(404, "Action not found")
    if a.get("expires_at") and a["expires_at"] < core.now_iso() and a["status"] == "pending":
        await db.ai_actions.update_one({"id": action_id}, {"$set": {"status": "expired"}})
        raise HTTPException(410, "This suggestion has expired")
    new_status = "approved" if approve else "rejected"
    # Atomic claim, so an action can never run twice
    res = await db.ai_actions.update_one({"id": action_id, "status": "pending"},
                                         {"$set": {"status": new_status, "decided_by": u.user_id, "decided_at": core.now_iso()}})
    if res.modified_count == 0:
        raise HTTPException(409, f"Action already {a['status']}")
    await core.audit(u.company_id, f"ai_action_{new_status}", u.user_id, a.get("target_user_id"), a["params"].get("task_id"),
                     None, {"type": a["type"], "summary": a["summary"], "source": a["source"]})
    if not approve:
        return {**a, "status": "rejected"}
    try:
        result = await execute_action(a, u)
        upd = {"status": "done", "result": result}
    except HTTPException as e:
        upd = {"status": "failed", "result": {"error": e.detail}}
    except Exception as e:  # pragma: no cover - defensive
        log.exception("AI action failed")
        upd = {"status": "failed", "result": {"error": e.__class__.__name__}}
    await db.ai_actions.update_one({"id": action_id}, {"$set": upd})
    if a.get("insight_id") and upd["status"] == "done":
        await db.autopilot_insights.update_one({"id": a["insight_id"]}, {"$set": {"status": "resolved", "updated_at": core.now_iso()}})
    return {**a, **upd, "decided_by": u.user_id}


@api.post("/ai/actions/{action_id}/approve")
async def approve_action(action_id: str, u: TokenUser = Depends(current_user)):
    return await decide_action(action_id, u, True)


@api.post("/ai/actions/{action_id}/reject")
async def reject_action(action_id: str, u: TokenUser = Depends(current_user)):
    return await decide_action(action_id, u, False)


# =====================================================================================
# JARVIS — AI assistant with role-scoped tools
# =====================================================================================
async def _visible_tasks(u: TokenUser, status: Optional[str] = None) -> List[dict]:
    return await core.list_tasks(u=u, status_=status, priority=None, scope="auto")


async def _visible_people(u: TokenUser) -> List[dict]:
    if u.role in ("super_admin", "hr"):
        return await db.users.find({"company_id": u.company_id, "active": True}, {"_id": 0, "password_hash": 0}).to_list(100000)
    people = await core.list_users(u)
    return [p for p in people if p.get("active", True)]


def _short_task(t: dict) -> dict:
    return {k: t.get(k) for k in ("id", "title", "status", "priority", "due_date", "assigned_to_user_id", "type", "blocker_text")}


async def resolve_person(u: TokenUser, ref: Optional[str]) -> dict:
    ref = (ref or "").strip()
    if not ref or ref.lower() in ("me", "myself", "i", u.name.lower(), u.email.lower()):
        return await db.users.find_one({"id": u.user_id}, {"_id": 0, "password_hash": 0})
    people = await _visible_people(u)
    low = ref.lower().lstrip("@")
    for p in people:
        if low in (p["id"], p["email"].lower()):
            return p
    exact = [p for p in people if p["name"].lower() == low]
    if len(exact) == 1:
        return exact[0]
    partial = [p for p in people if low in p["name"].lower() or p["name"].lower().split()[0] == low]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise ValueError(f"'{ref}' matches several people: {', '.join(p['name'] for p in partial[:5])}")
    raise ValueError(f"No person called '{ref}' that you can see")


async def resolve_task(u: TokenUser, ref: Optional[str]) -> dict:
    ref = (ref or "").strip()
    if not ref:
        raise ValueError("Which task?")
    tasks = await _visible_tasks(u)
    for t in tasks:
        if t["id"] == ref or t["id"].startswith(ref) and len(ref) >= 6:
            return t
    low = ref.lower()
    exact = [t for t in tasks if t["title"].lower() == low]
    if len(exact) == 1:
        return exact[0]
    partial = [t for t in tasks if low in t["title"].lower()]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise ValueError(f"'{ref}' matches several tasks: " + "; ".join(f"{t['title']} ({t['id'][:8]})" for t in partial[:5]))
    raise ValueError(f"No task matching '{ref}' that you can see")


async def _names(company_id: str) -> Dict[str, str]:
    return {x["id"]: x["name"] for x in await db.users.find({"company_id": company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}


# ---- read tools ----
async def tool_my_tasks(u: TokenUser, args: dict) -> dict:
    status = args.get("status")
    tasks = [t for t in await _visible_tasks(u, status) if t["assigned_to_user_id"] == u.user_id]
    if not status:
        tasks = [t for t in tasks if t["status"] != "done"]
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    tasks.sort(key=lambda t: (order.get(t["priority"], 4), t.get("due_date") or "9999"))
    return {"count": len(tasks), "tasks": [_short_task(t) for t in tasks[:25]]}


async def tool_search_tasks(u: TokenUser, args: dict) -> dict:
    qtxt = (args.get("query") or "").lower()
    names = await _names(u.company_id)
    tasks = await _visible_tasks(u, args.get("status"))
    hits = [t for t in tasks if not qtxt or qtxt in t["title"].lower() or qtxt in (t.get("description") or "").lower()]
    return {"count": len(hits), "tasks": [{**_short_task(t), "assignee": names.get(t["assigned_to_user_id"])} for t in hits[:25]]}


async def tool_team_overview(u: TokenUser, args: dict) -> dict:
    people = await _visible_people(u)
    if u.role == "supervisor":
        scope = set(await core.supervised_ids(u)) | {u.user_id}
        people = [p for p in people if p["id"] in scope]
    elif u.role not in ("super_admin", "hr"):
        people = [p for p in people if p["id"] == u.user_id]
    today = core.today_utc().isoformat()
    week = _week_bounds(None)
    out = []
    for p in people[:200]:
        open_q = {"company_id": u.company_id, "assigned_to_user_id": p["id"], "status": {"$ne": "done"}, "archived": {"$ne": True}}
        upd = await db.daily_updates.find_one({"company_id": u.company_id, "user_id": p["id"], "date": today}, {"_id": 0, "mood_score": 1, "blocker_text": 1})
        ts = await _timesheet(u.company_id, [p["id"]], week)
        out.append({"name": p["name"], "role": p["role"],
                    "open_tasks": await db.tasks.count_documents(open_q),
                    "critical": await db.tasks.count_documents({**open_q, "priority": "critical"}),
                    "blocked": await db.tasks.count_documents({**open_q, "status": "blocked"}),
                    "updated_today": bool(upd), "mood_today": (upd or {}).get("mood_score"),
                    "blocker_today": (upd or {}).get("blocker_text"),
                    "hours_this_week": round(ts["total_minutes"] / 60, 1)})
    return {"people": out}


async def tool_blockers(u: TokenUser, args: dict) -> dict:
    names = await _names(u.company_id)
    blocked = [t for t in await _visible_tasks(u, "blocked")]
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": (core.today_utc() - timedelta(days=2)).isoformat()},
                         "blocker_text": {"$nin": [None, ""]}}
    if u.role == "supervisor":
        q["user_id"] = {"$in": await core.supervised_ids(u) + [u.user_id]}
    elif u.role not in ("super_admin", "hr"):
        q["user_id"] = u.user_id
    reported = await db.daily_updates.find(q, {"_id": 0, "user_id": 1, "date": 1, "blocker_text": 1}).to_list(200)
    return {"blocked_tasks": [{**_short_task(t), "assignee": names.get(t["assigned_to_user_id"])} for t in blocked[:30]],
            "reported_blockers": [{"person": names.get(r["user_id"]), "date": r["date"], "blocker": r["blocker_text"]} for r in reported]}


async def tool_timesheet(u: TokenUser, args: dict) -> dict:
    user_id = None
    if args.get("person"):
        user_id = (await resolve_person(u, args["person"]))["id"]
    ids = await _scoped_user_ids(u, user_id, False)
    ts = await _timesheet(u.company_id, ids, _week_bounds(args.get("week_start")))
    return {"total_hours": round(ts["total_minutes"] / 60, 1),
            "by_task": [{"task": r["title"], "hours": round(r["total"] / 60, 2)} for r in ts["rows"]],
            "by_day_hours": {d: round(m / 60, 2) for d, m in ts["totals_by_day"].items()}}


async def tool_insights(u: TokenUser, args: dict) -> dict:
    rows = await visible_insights(u, "open")
    return {"count": len(rows), "insights": [{k: r.get(k) for k in ("severity", "type", "title", "detail")} for r in rows[:20]]}


# ---- write tools: they only create proposals ----
async def tool_create_task(u: TokenUser, args: dict, proposals: list) -> dict:
    title = (args.get("title") or "").strip()
    if not title:
        return {"error": "title is required"}
    try:
        person = await resolve_person(u, args.get("assignee"))
    except ValueError as e:
        return {"error": str(e)}
    priority = (args.get("priority") or "medium").lower()
    if priority not in core.PRIORITIES:
        priority = "medium"
    due = args.get("due_date")
    if due:
        try:
            due = date.fromisoformat(str(due)[:10]).isoformat()
        except ValueError:
            due = None
    ttype = args.get("type") if args.get("type") in ("technical", "operational", "hr", "general") else "general"
    who = "you" if person["id"] == u.user_id else person["name"]
    summary = f"Create task '{title}' for {who} (priority {priority}{', due ' + due if due else ''})"
    a = await propose(u, "create_task", {"title": title, "description": args.get("description") or "", "assignee_id": person["id"],
                                         "priority": priority, "due_date": due, "type": ttype},
                      summary, source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=person["id"])
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"], "note": "Waiting for the user to approve"}


async def tool_update_status(u: TokenUser, args: dict, proposals: list) -> dict:
    if args.get("status") not in core.TASK_STATUSES:
        return {"error": f"status must be one of {core.TASK_STATUSES}"}
    try:
        t = await resolve_task(u, args.get("task"))
    except ValueError as e:
        return {"error": str(e)}
    summary = f"Mark '{t['title']}' as {args['status'].replace('_', ' ')}"
    a = await propose(u, "update_task_status", {"task_id": t["id"], "status": args["status"]}, summary,
                      source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=t["assigned_to_user_id"])
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"]}


async def tool_change_priority(u: TokenUser, args: dict, proposals: list) -> dict:
    np_ = (args.get("new_priority") or "").lower()
    reason = (args.get("reason") or "").strip()
    if np_ not in core.PRIORITIES:
        return {"error": "new_priority must be low, medium, high or critical"}
    if len(reason) < 10:
        return {"error": "A reason of at least 10 characters is required — ask the user why"}
    try:
        t = await resolve_task(u, args.get("task"))
    except ValueError as e:
        return {"error": str(e)}
    summary = f"Change priority of '{t['title']}' from {t['priority']} to {np_} — {reason}"
    a = await propose(u, "change_priority", {"task_id": t["id"], "new_priority": np_, "reason": reason}, summary,
                      source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=t["assigned_to_user_id"])
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"]}


async def tool_log_time(u: TokenUser, args: dict, proposals: list) -> dict:
    try:
        minutes = float(args.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if not 1 <= minutes <= MAX_ENTRY_MIN:
        return {"error": "minutes must be between 1 and 720"}
    task_id, label = None, "general work"
    if args.get("task"):
        try:
            t = await resolve_task(u, args["task"])
            task_id, label = t["id"], f"'{t['title']}'"
        except ValueError as e:
            return {"error": str(e)}
    d = args.get("date") or core.today_utc().isoformat()
    try:
        d = date.fromisoformat(str(d)[:10]).isoformat()
    except ValueError:
        return {"error": "date must be YYYY-MM-DD"}
    summary = f"Log {minutes:g} min on {label} for {d}" + (f" — {args['note']}" if args.get("note") else "")
    a = await propose(u, "log_time", {"task_id": task_id, "minutes": minutes, "date": d, "note": args.get("note")}, summary,
                      source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=u.user_id)
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"]}


async def tool_request_leave(u: TokenUser, args: dict, proposals: list) -> dict:
    try:
        s = date.fromisoformat(str(args.get("start_date"))[:10])
        e = date.fromisoformat(str(args.get("end_date") or args.get("start_date"))[:10])
    except ValueError:
        return {"error": "start_date/end_date must be YYYY-MM-DD"}
    if e < s:
        return {"error": "end_date is before start_date"}
    summary = f"Request {args.get('leave_type') or 'annual'} leave {s.isoformat()} → {e.isoformat()}"
    a = await propose(u, "request_leave", {"start_date": s.isoformat(), "end_date": e.isoformat(),
                                           "leave_type": args.get("leave_type") or "annual", "reason": args.get("reason")},
                      summary, source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=u.user_id)
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"]}


async def tool_send_nudge(u: TokenUser, args: dict, proposals: list) -> dict:
    msg = (args.get("message") or "").strip()
    if not msg:
        return {"error": "message is required"}
    try:
        person = await resolve_person(u, args.get("person"))
    except ValueError as e:
        return {"error": str(e)}
    summary = f"Send a reminder to {person['name']}: “{msg[:140]}”"
    a = await propose(u, "send_nudge", {"to_user_id": person["id"], "message": msg[:500]}, summary,
                      source="jarvis", approver_ids=[u.user_id], created_by=u.user_id, target_user_id=person["id"])
    proposals.append(a)
    return {"proposed": summary, "action_id": a["id"]}


def _obj(props: dict, required: Optional[List[str]] = None) -> dict:
    return {"type": "object", "properties": props, **({"required": required} if required else {})}


S = {"type": "string"}
TOOLS: Dict[str, Dict[str, Any]] = {
    "get_my_tasks": {"kind": "read", "fn": tool_my_tasks, "description": "List the user's own tasks (open ones by default).",
                     "params": _obj({"status": {**S, "enum": list(core.TASK_STATUSES)}})},
    "search_tasks": {"kind": "read", "fn": tool_search_tasks, "description": "Search all tasks the user is allowed to see by text and/or status.",
                     "params": _obj({"query": S, "status": {**S, "enum": list(core.TASK_STATUSES)}})},
    "team_overview": {"kind": "read", "fn": tool_team_overview, "description": "Per-person workload, criticals, blockers, mood and hours this week (managers see their scope).",
                      "params": _obj({})},
    "find_blockers": {"kind": "read", "fn": tool_blockers, "description": "Blocked tasks and blockers reported in recent daily updates.",
                      "params": _obj({})},
    "get_timesheet": {"kind": "read", "fn": tool_timesheet, "description": "Hours logged per task/day for a week (default this week, default the user).",
                      "params": _obj({"week_start": {**S, "description": "YYYY-MM-DD"}, "person": S})},
    "get_insights": {"kind": "read", "fn": tool_insights, "description": "Open risks found by the autopilot (overload, missed updates, SLA, overdue...).",
                     "params": _obj({})},
    "create_task": {"kind": "write", "fn": tool_create_task, "description": "Propose creating a task. assignee is a person's name/email or 'me'.",
                    "params": _obj({"title": S, "assignee": S, "priority": {**S, "enum": list(core.PRIORITIES)},
                                    "due_date": {**S, "description": "YYYY-MM-DD"}, "description": S,
                                    "type": {**S, "enum": ["technical", "operational", "hr", "general"]}}, ["title"])},
    "update_task_status": {"kind": "write", "fn": tool_update_status, "description": "Propose changing a task's status. task = title or id.",
                           "params": _obj({"task": S, "status": {**S, "enum": list(core.TASK_STATUSES)}}, ["task", "status"])},
    "change_priority": {"kind": "write", "fn": tool_change_priority, "description": "Propose a priority change; a reason (10+ chars) is mandatory.",
                        "params": _obj({"task": S, "new_priority": {**S, "enum": list(core.PRIORITIES)}, "reason": S}, ["task", "new_priority", "reason"])},
    "log_time": {"kind": "write", "fn": tool_log_time, "description": "Propose logging time worked (minutes) on a task or general work.",
                 "params": _obj({"minutes": {"type": "number"}, "task": S, "date": {**S, "description": "YYYY-MM-DD"}, "note": S}, ["minutes"])},
    "request_leave": {"kind": "write", "fn": tool_request_leave, "description": "Propose a leave request for the user.",
                      "params": _obj({"start_date": S, "end_date": S, "leave_type": S, "reason": S}, ["start_date"])},
    "send_nudge": {"kind": "write", "fn": tool_send_nudge, "description": "Propose sending a reminder notification to a person.",
                   "params": _obj({"person": S, "message": S}, ["person", "message"])},
}


async def run_tool(u: TokenUser, name: str, args: dict, proposals: list) -> dict:
    tool = TOOLS.get(name)
    if not tool:
        return {"error": f"unknown tool {name}"}
    try:
        if tool["kind"] == "read":
            return await tool["fn"](u, args or {})
        return await tool["fn"](u, args or {}, proposals)
    except HTTPException as e:
        return {"error": e.detail}
    except Exception as e:
        log.exception(f"Jarvis tool {name} failed")
        return {"error": f"tool failed: {e.__class__.__name__}"}


def _system_prompt(u: TokenUser, plan: str) -> str:
    return (
        f"You are Jarvis, the AI chief-of-staff inside Smart WorkLog. You are talking to {u.name} (role: {u.role}, plan: {plan}). "
        f"Today is {core.today_utc().isoformat()} (UTC). Be brief, warm and concrete; use short bullet lists. "
        "Always use tools to look things up — never invent tasks, people, numbers or IDs. "
        "Write tools (create_task, update_task_status, change_priority, log_time, request_leave, send_nudge) do NOT change anything: "
        "they create a suggestion that the user must approve with a button. After proposing, say clearly that it is waiting for approval. "
        "If a tool returns an error, explain it or ask a short follow-up question. Reply in the user's language."
    )


class ChatTurn(BaseModel):
    role: str  # "user" | "assistant"
    text: str


class ChatIn(BaseModel):
    message: str
    history: List[ChatTurn] = []


def _gemini_tool_turn(system: str, contents: list):
    from google.genai import types
    decls = [types.FunctionDeclaration(name=n, description=t["description"], parameters_json_schema=t["params"]) for n, t in TOOLS.items()]
    config = types.GenerateContentConfig(
        system_instruction=system, tools=[types.Tool(function_declarations=decls)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
    from worklog import ai as _ai  # read the live client (it is created lazily)
    return _ai._gemini_client.models.generate_content(model=AI_MODEL, contents=contents, config=config)


async def _jarvis_gemini(u: TokenUser, message: str, history: List[ChatTurn], proposals: list, used: list) -> Optional[str]:
    if not core._ensure_gemini():
        return None
    from google.genai import types
    plan = plan_of(await core.get_company(u.company_id))
    contents = [types.Content(role="user" if h.role == "user" else "model", parts=[types.Part.from_text(text=h.text[:4000])])
                for h in history[-10:]]
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=message[:4000])]))
    for _ in range(6):
        await consume_ai_quota(u.company_id, user_id=u.user_id)
        resp = await asyncio.to_thread(_gemini_tool_turn, _system_prompt(u, plan), contents)
        calls = resp.function_calls or []
        if not calls:
            return (resp.text or "").strip() or None
        contents.append(resp.candidates[0].content)
        parts = []
        for fc in calls:
            used.append(fc.name)
            result = await run_tool(u, fc.name, dict(fc.args or {}), proposals)
            parts.append(types.Part.from_function_response(name=fc.name, response={"result": json.loads(json.dumps(result, default=str))}))
        contents.append(types.Content(role="user", parts=parts))
    return "I ran out of steps working on that — could you narrow the request?"


# ---- offline fallback: understands the most common requests without an AI key ----
_PRI = r"(?P<pri>critical|high|medium|low)"


def _fmt_tasks(tasks: List[dict]) -> str:
    if not tasks:
        return "Nothing found."
    return "\n".join(f"• [{t['priority'].upper()}] {t['title']} — {t['status'].replace('_', ' ')}"
                     + (f" (due {str(t['due_date'])[:10]})" if t.get("due_date") else "")
                     + (f" → {t['assignee']}" if t.get("assignee") else "") for t in tasks[:15])


async def _jarvis_rules(u: TokenUser, message: str, proposals: list, used: list) -> str:
    m = message.strip()
    low = m.lower()

    async def call(name, args):
        used.append(name)
        return await run_tool(u, name, args, proposals)

    mt = re.match(r"^(?:please\s+)?(?:create|add|new)\s+(?:a\s+)?task[:\s]+(?P<title>.+?)(?:\s+for\s+(?P<who>[\w.@ -]+?))?(?:\s*,?\s*(?:priority\s+)?" + _PRI + r"(?:\s+priority)?)?(?:\s+(?:due|by)\s+(?P<due>\d{4}-\d{2}-\d{2}))?\s*$", m, re.I)
    if mt:
        r = await call("create_task", {"title": mt.group("title").strip(" ,"), "assignee": mt.group("who") or "me",
                                       "priority": (mt.group("pri") or "medium").lower(), "due_date": mt.group("due")})
        return r.get("error") or f"Here's what I'd do — {r['proposed']}. Approve it below."
    ml = re.match(r"^(?:log|track)\s+(?P<n>\d+(?:\.\d+)?)\s*(?P<u>h|hr|hrs|hours?|m|min|mins|minutes?)\b(?:\s+(?:on|for)\s+(?P<task>.+))?$", m, re.I)
    if ml:
        n = float(ml.group("n")) * (60 if ml.group("u").lower().startswith("h") else 1)
        r = await call("log_time", {"minutes": n, "task": (ml.group("task") or "").strip() or None})
        return r.get("error") or f"Ready to {r['proposed'][0].lower()}{r['proposed'][1:]}. Approve it below."
    mr = re.match(r"^(?:remind|nudge)\s+(?P<who>[\w.@ -]+?)\s+(?:to|about)\s+(?P<msg>.+)$", m, re.I)
    if mr:
        r = await call("send_nudge", {"person": mr.group("who"), "message": mr.group("msg")})
        return r.get("error") or f"{r['proposed']}. Approve it below."
    mb = re.match(r"^(?:mark|set)\s+(?P<task>.+?)\s+(?:as\s+)?(?P<st>done|in progress|blocked|todo)$", m, re.I)
    if mb:
        r = await call("update_task_status", {"task": mb.group("task"), "status": mb.group("st").lower().replace(" ", "_")})
        return r.get("error") or f"{r['proposed']}. Approve it below."
    if re.search(r"block", low):
        r = await call("find_blockers", {})
        out = ["*Blocked tasks*", _fmt_tasks(r["blocked_tasks"])]
        if r["reported_blockers"]:
            out += ["*Recently reported blockers*"] + [f"• {b['person']}: {b['blocker']}" for b in r["reported_blockers"][:10]]
        return "\n".join(out)
    if re.search(r"timesheet|hours|how much time|logged", low):
        r = await call("get_timesheet", {})
        lines = [f"You've logged *{r['total_hours']}h* this week."] + [f"• {x['task']}: {x['hours']}h" for x in r["by_task"][:10]]
        return "\n".join(lines)
    if re.search(r"risk|insight|autopilot|ultron|alert", low):
        r = await call("get_insights", {})
        if not r["insights"]:
            return "No open risks right now. 🎉"
        return "\n".join(f"• [{i['severity'].upper()}] {i['title']}" for i in r["insights"])
    if re.search(r"team|overview|everyone|workload", low) and u.role in MANAGER_ROLES:
        r = await call("team_overview", {})
        return "\n".join(f"• {p['name']}: {p['open_tasks']} open ({p['critical']} critical, {p['blocked']} blocked), "
                         f"{p['hours_this_week']}h this week, {'updated' if p['updated_today'] else 'no update yet'} today"
                         for p in r["people"]) or "No one in your scope yet."
    if re.search(r"my tasks|my plate|what should i|to ?do|focus|priorit", low):
        r = await call("get_my_tasks", {})
        return f"You have {r['count']} open task(s), most urgent first:\n" + _fmt_tasks(r["tasks"])
    if low.startswith(("find ", "search ", "where is ")):
        r = await call("search_tasks", {"query": re.sub(r"^(find|search|where is)\s+", "", low)})
        return _fmt_tasks(r["tasks"])
    return ("I can help with:\n• “what's on my plate?”\n• “what's blocking the team?”\n• “team overview”\n"
            "• “create task Prepare Q3 deck for Ravi high due 2026-07-01”\n• “log 45 min on Q3 deck”\n"
            "• “remind Ravi to send the report”\n• “mark Q3 deck as done”\n• “show my timesheet” / “any risks?”\n"
            "(Full natural-language understanding turns on when GEMINI_API_KEY is configured.)")


async def jarvis_chat(u: TokenUser, message: str, history: Optional[List[ChatTurn]] = None) -> dict:
    if not has_feature(await core.get_company(u.company_id), "jarvis"):
        raise HTTPException(402, "Jarvis is not included in your plan")
    message = (message or "").strip()
    if not message:
        raise HTTPException(400, "Say something")
    proposals: list = []
    used: list = []
    reply, mode, note = None, "ai", None
    try:
        reply = await _jarvis_gemini(u, message, history or [], proposals, used)
    except HTTPException as e:
        if e.status_code != 429:
            raise
        note = str(e.detail)  # AI quota used up → keep working with the built-in rules
    except Exception as e:
        log.warning(f"Jarvis AI failed, using rules: {e.__class__.__name__}")
        reply = None
    if not reply:
        mode = "rules"
        reply = await _jarvis_rules(u, message, proposals, used)
        if note:
            reply = f"_{note}_\n\n{reply}"
    await db.jarvis_log.insert_one({"id": core.gen_id(), "company_id": u.company_id, "user_id": u.user_id,
                                    "message": message[:2000], "reply": reply[:4000], "tools": used, "mode": mode,
                                    "action_ids": [p["id"] for p in proposals], "created_at": core.now_iso()})
    return {"reply": reply, "proposals": proposals, "tools_used": used, "mode": mode}


@api.post("/jarvis/chat")
async def jarvis_chat_route(body: ChatIn, u: TokenUser = Depends(current_user)):
    return await jarvis_chat(u, body.message, body.history)


@api.get("/jarvis/suggestions")
async def jarvis_suggestions(u: TokenUser = Depends(current_user)):
    base = ["What's on my plate today?", "Show my timesheet", "Any risks I should know about?"]
    if u.role in MANAGER_ROLES:
        base = ["Team overview", "What's blocking the team?"] + base
    return {"suggestions": base}


# ---- Telegram: /jarvis, /ask, /pending, /approve, /reject, /log ----
def _fmt_proposals(props: List[dict]) -> str:
    return "\n".join(f"• {p['summary']}\n  → /approve {p['id'][:8]}  or  /reject {p['id'][:8]}" for p in props)


async def _find_action_by_prefix(u: TokenUser, prefix: str) -> Optional[dict]:
    prefix = prefix.strip().lower()
    if len(prefix) < 6:
        return None
    for a in await _actions_for(u, "pending", 200):
        if a["id"].startswith(prefix):
            return a
    return None


async def _telegram_hook(user_doc: dict, text: str) -> Optional[str]:
    raw = text.strip()
    low = raw.lower()
    u = token_user_of(user_doc)
    m = re.match(r"^(?:/jarvis|/ask|jarvis[,:]?)\s+(.+)$", raw, re.I | re.S)
    if m:
        try:
            res = await jarvis_chat(u, m.group(1))
        except HTTPException as e:
            return str(e.detail)
        out = res["reply"]
        if res["proposals"]:
            out += "\n\n*Needs your approval:*\n" + _fmt_proposals(res["proposals"])
        return out
    if low in ("/pending", "/approvals"):
        acts = await _actions_for(u, "pending", 20)
        return ("*Waiting for your approval:*\n" + _fmt_proposals(acts)) if acts else "Nothing waiting for your approval."
    m = re.match(r"^/(approve|reject)\s+(\S+)$", low)
    if m:
        a = await _find_action_by_prefix(u, m.group(2))
        if not a:
            return "I couldn't find that pending suggestion. Send /pending to see the list."
        try:
            res = await decide_action(a["id"], u, m.group(1) == "approve")
        except HTTPException as e:
            return str(e.detail)
        if res["status"] == "done":
            return f"✅ Done: {a['summary']}"
        if res["status"] == "rejected":
            return f"Dismissed: {a['summary']}"
        return f"⚠️ Couldn't do it: {(res.get('result') or {}).get('error')}"
    m = re.match(r"^/log\s+(\d+(?:\.\d+)?)\s*(h|m)?\s*(.*)$", low)
    if m:  # explicit human command → logs directly
        mins = float(m.group(1)) * (60 if m.group(2) == "h" else 1)
        try:
            e = await _create_manual_entry(u, ManualEntryIn(date=core.today_utc().isoformat(), minutes=mins, note=raw.split(None, 2)[2] if len(raw.split(None, 2)) > 2 else None), user_doc.get("_channel", "telegram"))
        except HTTPException as ex:
            return str(ex.detail)
        return f"⏱ Logged {e['minutes']:g} min for today."
    return None


core.TELEGRAM_COMMAND_HOOKS.append(_telegram_hook)


# =====================================================================================
# ULTRON AUTOPILOT — risk detection + suggested actions
# =====================================================================================
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
SENSITIVE_TYPES = {"burnout_risk"}


async def _approvers_for(company_id: str, subject: dict) -> List[str]:
    ids = [x["id"] for x in await db.users.find({"company_id": company_id, "role": {"$in": ["hr", "super_admin"]}, "active": True},
                                                {"_id": 0, "id": 1}).to_list(1000)]
    if subject.get("supervisor_id"):
        ids.append(subject["supervisor_id"])
    return [i for i in ids if i]


def _recent_weekdays(today: date, n: int) -> List[date]:
    out, d = [], today - timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


async def run_autopilot(company_id: str) -> dict:
    company = await core.get_company(company_id)
    if not company or not has_feature(company, "autopilot") or not settings_of(company)["autopilot_enabled"]:
        return {"company_id": company_id, "skipped": True}
    now, today = _now(), core.today_utc()
    people = await db.users.find({"company_id": company_id, "active": True}, {"_id": 0, "password_hash": 0}).to_list(100000)
    by_id = {p["id"]: p for p in people}
    solo = len(people) == 1
    open_tasks = await db.tasks.find({"company_id": company_id, "status": {"$ne": "done"}, "archived": {"$ne": True}}, {"_id": 0}).to_list(100000)
    found: List[dict] = []  # (insight, optional action spec)

    def add(type_, severity, subject_id, key, title, detail, action=None):
        found.append({"type": type_, "severity": severity, "subject_user_id": subject_id, "key": f"{type_}:{key}",
                      "title": title, "detail": detail, "action": action})

    # 1) Critical tasks not acknowledged within 30 minutes (SLA)
    for t in open_tasks:
        if t["priority"] == "critical" and not t.get("acknowledged_at"):
            since = _parse_dt(t.get("updated_at")) or now
            mins = (now - since).total_seconds() / 60
            if mins > 30 and t["assigned_to_user_id"] in by_id:
                who = by_id[t["assigned_to_user_id"]]
                add("sla_breach", "high", who["id"], t["id"], f"Critical task unacknowledged for {int(mins)} min: {t['title']}",
                    f"{who['name']} has not acknowledged this critical task.",
                    ("send_nudge", {"to_user_id": who["id"], "message": f"Please acknowledge the critical task '{t['title']}'", "task_id": t["id"]},
                     f"Remind {who['name']} to acknowledge '{t['title']}'"))

    # 2) Overdue tasks (grouped per person)
    overdue: Dict[str, List[dict]] = {}
    for t in open_tasks:
        if t.get("due_date") and str(t["due_date"])[:10] < today.isoformat() and t["assigned_to_user_id"] in by_id:
            overdue.setdefault(t["assigned_to_user_id"], []).append(t)
    for uid, ts in overdue.items():
        add("overdue", "medium", uid, uid, f"{by_id[uid]['name']} has {len(ts)} overdue task(s)",
            "; ".join(f"{t['title']} (due {str(t['due_date'])[:10]})" for t in ts[:5]),
            ("send_nudge", {"to_user_id": uid, "message": f"You have {len(ts)} overdue task(s): " + ", ".join(t["title"] for t in ts[:3]) + ". Please update the due dates or status."},
             f"Remind {by_id[uid]['name']} about {len(ts)} overdue task(s)"))

    # 3) Stale in-progress (no change for 5+ days) and long-blocked (2+ days)
    for t in open_tasks:
        upd = _parse_dt(t.get("updated_at")) or now
        age = (now - upd).days
        who = by_id.get(t["assigned_to_user_id"])
        if not who:
            continue
        if t["status"] == "in_progress" and age >= 5:
            add("stale_task", "low", who["id"], t["id"], f"No progress for {age} days: {t['title']}", f"Assigned to {who['name']}.",
                ("send_nudge", {"to_user_id": who["id"], "message": f"'{t['title']}' hasn't moved for {age} days — is it still on track?", "task_id": t["id"]},
                 f"Ask {who['name']} for a status on '{t['title']}'"))
        if t["status"] == "blocked" and age >= 2:
            add("long_blocked", "high", who["id"], t["id"], f"Blocked for {age} days: {t['title']}",
                f"{who['name']}'s task is blocked: {t.get('blocker_text') or 'no reason given'}.", None)

    # 4) Overload: several criticals, many urgent tasks or too many hours
    week = [today - timedelta(days=i) for i in range(6, -1, -1)]
    load = {p["id"]: sum(1 for t in open_tasks if t["assigned_to_user_id"] == p["id"]) for p in people}
    for p in people:
        mine = [t for t in open_tasks if t["assigned_to_user_id"] == p["id"]]
        crit = sum(1 for t in mine if t["priority"] == "critical")
        urgent = sum(1 for t in mine if t["priority"] in ("critical", "high"))
        hours = (await _timesheet(company_id, [p["id"]], week))["total_minutes"] / 60
        reasons = []
        if crit >= 2:
            reasons.append(f"{crit} critical tasks at once")
        if urgent >= 6:
            reasons.append(f"{urgent} high/critical tasks open")
        if hours > float((await policies.effective(p, company))["overload_hours_week"]):
            reasons.append(f"{hours:.0f}h logged in 7 days")
        if not reasons:
            continue
        action = None
        if not solo:
            peers = [q for q in people if q["id"] != p["id"] and q["role"] not in ("super_admin", "hr")
                     and ((p.get("supervisor_id") and q.get("supervisor_id") == p.get("supervisor_id")) or (p.get("team_id") and q.get("team_id") == p.get("team_id")))]
            movable = sorted([t for t in mine if t["priority"] in ("medium", "high") and t["status"] == "todo"],
                             key=lambda t: t.get("created_at") or "", reverse=True)
            if peers and movable:
                best = min(peers, key=lambda q: load.get(q["id"], 0))
                if load.get(best["id"], 0) + 2 < len(mine):
                    t = movable[0]
                    action = ("reassign_task", {"task_id": t["id"], "to_user_id": best["id"],
                                                "reason": f"Autopilot: rebalancing — {p['name']} is overloaded ({', '.join(reasons)})"},
                              f"Move '{t['title']}' from {p['name']} to {best['name']} ({load.get(best['id'], 0)} open tasks)")
        add("overload", "high" if crit >= 2 else "medium", p["id"], p["id"], f"{p['name']} looks overloaded", "; ".join(reasons), action)

    # 5) Missed daily updates (2 working days), skipping people on approved leave
    if not solo:
        days = _recent_weekdays(today, 2)
        for p in people:
            if p["role"] == "super_admin" or (p.get("created_at") or "") > days[-1].isoformat():
                continue
            had = await db.daily_updates.count_documents({"company_id": company_id, "user_id": p["id"],
                                                          "date": {"$gte": days[-1].isoformat(), "$lte": today.isoformat()}})
            on_leave = await db.leaves.count_documents({"company_id": company_id, "user_id": p["id"], "status": "approved",
                                                        "start_date": {"$lte": days[0].isoformat()}, "end_date": {"$gte": days[-1].isoformat()}})
            if not had and not on_leave:
                add("missed_updates", "medium", p["id"], p["id"], f"No daily update from {p['name']} for 2 working days", "",
                    ("send_nudge", {"to_user_id": p["id"], "message": "Quick reminder to post your daily update — it takes a minute (or just message the bot)."},
                     f"Remind {p['name']} to post a daily update"))

    # 6) Burnout signals from mood (sensitive: managers only)
    for p in people:
        ups = await db.daily_updates.find({"company_id": company_id, "user_id": p["id"]}, {"_id": 0, "mood_score": 1, "date": 1}) \
            .sort("date", -1).to_list(3)
        if len(ups) == 3 and sum(u_.get("mood_score", 3) for u_ in ups) / 3 <= 2:
            add("burnout_risk", "high", p["id"], p["id"], f"Low mood trend for {p['name']}",
                "Average mood ≤ 2/5 over the last 3 updates — consider a 1:1 check-in.", None)

    # ---- persist: upsert open insights, auto-resolve the ones that disappeared, create suggestions ----
    seen_keys = set()
    created_actions = 0
    for f in found:
        seen_keys.add(f["key"])
        existing = await db.autopilot_insights.find_one({"company_id": company_id, "key": f["key"], "status": {"$in": ["open", "dismissed"]}}, {"_id": 0})
        if existing and existing["status"] == "dismissed":
            continue
        doc = {k: f[k] for k in ("type", "severity", "subject_user_id", "key", "title", "detail")}
        doc["sensitive"] = f["type"] in SENSITIVE_TYPES
        if existing:
            await db.autopilot_insights.update_one({"id": existing["id"]}, {"$set": {**doc, "updated_at": core.now_iso()}})
            insight_id = existing["id"]
        else:
            insight_id = core.gen_id()
            await db.autopilot_insights.insert_one({**doc, "id": insight_id, "company_id": company_id, "status": "open",
                                                    "created_at": core.now_iso(), "updated_at": core.now_iso(), "action_id": None})
        if f["action"]:
            a_type, a_params, a_summary = f["action"]
            subject = by_id.get(f["subject_user_id"], {})
            approvers = await _approvers_for(company_id, subject)
            if not approvers:
                continue
            before = await db.ai_actions.count_documents({"company_id": company_id, "dedupe_key": f["key"], "status": "pending"})
            a = await propose(company_id, a_type, a_params, a_summary, source="autopilot", approver_ids=approvers,
                              created_by=None, target_user_id=f["subject_user_id"], dedupe_key=f["key"])
            if not before:
                created_actions += 1
                await db.ai_actions.update_one({"id": a["id"]}, {"$set": {"insight_id": insight_id}})
                for ap in approvers:
                    await core.notify(company_id, ap, "autopilot_suggestion", f"🤖 Autopilot suggests: {a_summary}")
            await db.autopilot_insights.update_one({"id": insight_id}, {"$set": {"action_id": a["id"]}})
    stale = await db.autopilot_insights.find({"company_id": company_id, "status": "open"}, {"_id": 0, "id": 1, "key": 1}).to_list(100000)
    resolved = 0
    for s_ in stale:
        if s_["key"] not in seen_keys:
            resolved += 1
            await db.autopilot_insights.update_one({"id": s_["id"]}, {"$set": {"status": "resolved", "updated_at": core.now_iso()}})
            await db.ai_actions.update_many({"company_id": company_id, "dedupe_key": s_["key"], "status": "pending"},
                                            {"$set": {"status": "expired", "result": {"note": "Issue resolved on its own"}}})
    await db.companies.update_one({"id": company_id}, {"$set": {"autopilot_last_run": core.now_iso()}})
    return {"company_id": company_id, "insights": len(found), "new_suggestions": created_actions, "auto_resolved": resolved}


async def visible_insights(u: TokenUser, status: str = "open") -> List[dict]:
    q: Dict[str, Any] = {"company_id": u.company_id}
    if status != "all":
        q["status"] = status
    if u.role == "supervisor":
        q["subject_user_id"] = {"$in": await core.supervised_ids(u) + [u.user_id]}
    elif u.role not in ("super_admin", "hr"):
        q["subject_user_id"] = u.user_id
        q["sensitive"] = {"$ne": True}
    rows = await db.autopilot_insights.find(q, {"_id": 0}).to_list(2000)
    names = await _names(u.company_id)
    for r in rows:
        r["subject_name"] = names.get(r.get("subject_user_id"))
    rows.sort(key=lambda r: (SEVERITY_ORDER.get(r["severity"], 3), r.get("updated_at") or ""))
    return rows


@api.get("/autopilot/insights")
async def list_insights(u: TokenUser = Depends(current_user), status: str = "open"):
    if status not in ("open", "resolved", "dismissed", "all"):
        raise HTTPException(400, "Invalid status")
    return await visible_insights(u, status)


@api.post("/autopilot/run")
async def autopilot_run(u: TokenUser = Depends(current_user)):
    company = await core.get_company(u.company_id)
    if u.role not in MANAGER_ROLES and not (plan_of(company) == "solo"):
        raise HTTPException(403, "Only managers can run the autopilot")
    if not has_feature(company, "autopilot"):
        raise HTTPException(402, "Autopilot is not included in your plan")
    last = _parse_dt(company.get("autopilot_last_run"))
    if last and (_now() - last).total_seconds() < 60:
        raise HTTPException(429, "Autopilot just ran — try again in a minute")
    return await run_autopilot(u.company_id)


@api.post("/autopilot/insights/{insight_id}/dismiss")
async def dismiss_insight(insight_id: str, u: TokenUser = Depends(current_user)):
    rows = {r["id"]: r for r in await visible_insights(u, "all")}
    ins = rows.get(insight_id)
    if not ins:
        raise HTTPException(404, "Insight not found")
    if u.role not in MANAGER_ROLES and ins.get("subject_user_id") != u.user_id:
        raise HTTPException(403, "Not allowed")
    await db.autopilot_insights.update_one({"id": insight_id}, {"$set": {"status": "dismissed", "dismissed_by": u.user_id, "updated_at": core.now_iso()}})
    await db.ai_actions.update_many({"company_id": u.company_id, "dedupe_key": ins["key"], "status": "pending"},
                                    {"$set": {"status": "rejected", "decided_by": u.user_id, "decided_at": core.now_iso()}})
    return {"ok": True}


@api.get("/autopilot/briefing")
async def autopilot_briefing(u: TokenUser = Depends(current_user)):
    rows = await visible_insights(u, "open")
    pending = await _actions_for(u, "pending", 50)
    if not rows:
        text = "All clear — no open risks in your scope right now."
    else:
        counts = {s: sum(1 for r in rows if r["severity"] == s) for s in ("high", "medium", "low")}
        text = (f"{len(rows)} open risk(s): {counts['high']} high, {counts['medium']} medium, {counts['low']} low. "
                f"Top: {rows[0]['title']}." + (f" {len(pending)} suggestion(s) await your approval." if pending else ""))
        if core.GEMINI_API_KEY:
            try:
                await consume_ai_quota(u.company_id, user_id=u.user_id)
                ai = await asyncio.to_thread(core._gemini_call,
                                             "You are Ultron, an operations autopilot. Write a 3-sentence briefing for a manager: what matters most "
                                             "and what to do first. Only use the facts given.",
                                             json.dumps([{k: r.get(k) for k in ("severity", "title", "detail")} for r in rows[:25]]))
                text = ai or text
            except HTTPException:
                pass
    return {"briefing": text, "open": len(rows), "pending_actions": len(pending)}


async def run_autopilot_all() -> List[dict]:
    out = []
    async for c in db.companies.find({}, {"_id": 0, "id": 1}):
        try:
            out.append(await run_autopilot(c["id"]))
        except Exception:
            log.exception(f"Autopilot failed for {c['id']}")
    return out


@api.post("/cron/autopilot", dependencies=[Depends(core._make_secret_dep)])
async def cron_autopilot(company_id: Optional[str] = Query(None)):
    if company_id:
        return await run_autopilot(company_id)
    return {"results": await run_autopilot_all(), "retention": await apply_retention_all()}


async def _scheduled_autopilot():
    await run_autopilot_all()


async def _scheduled_retention():
    await apply_retention_all()


core.SCHEDULED_JOBS.append((_scheduled_autopilot, {"minute": 17}, "autopilot_hourly"))
core.SCHEDULED_JOBS.append((_scheduled_retention, {"hour": 2, "minute": 41}, "retention_daily"))


async def _ensure_indexes():
    await db.time_entries.create_index("id", unique=True)  # also makes offline re-syncs safe
    await db.time_entries.create_index([("user_id", 1), ("ended_at", 1)])
    await db.time_entries.create_index([("company_id", 1), ("user_id", 1), ("date", 1)])
    await db.ai_actions.create_index("id", unique=True)
    await db.ai_actions.create_index([("company_id", 1), ("dedupe_key", 1), ("status", 1)])
    await db.autopilot_insights.create_index([("company_id", 1), ("key", 1), ("status", 1)])
    await db.ai_usage.create_index([("company_id", 1), ("date", 1)], unique=True)
    await db.jarvis_log.create_index([("company_id", 1), ("created_at", -1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
