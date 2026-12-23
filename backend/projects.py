"""Clients, projects, billable time and weekly timesheet approval (roadmap 2.4).

- Clients and projects (with an optional hourly rate and currency); a project is billable by default or not.
- Time entries carry project_id / client / billable. A task can belong to a project, so its timer inherits it.
- Weekly timesheets: people submit a week, their approvers (supervisor, HR, or approvers named in their policy)
  approve or send it back. A submitted or approved week is locked: entries can no longer be added or deleted.
- Billable report and CSV by client and project.

    GET/POST /api/clients              PATCH /api/clients/{id}
    GET/POST /api/projects             PATCH /api/projects/{id}       PATCH /api/tasks/{id}/project
    POST /api/timesheets/submit        GET /api/timesheets            POST /api/timesheets/{id}/decide
    GET  /api/projects/report          GET /api/projects/report.csv
"""
import csv
import io
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

import advanced
import server as core
from worklog import policies

api = core.api
TokenUser = core.TokenUser
current_user = core.current_user
MANAGE = ("super_admin", "hr", "supervisor")
CURRENCIES = ("INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


# ---------- clients & projects ----------
class ClientIn(BaseModel):
    name: str
    email: Optional[str] = None
    notes: Optional[str] = None
    active: Optional[bool] = None


class ProjectIn(BaseModel):
    name: str
    client_id: Optional[str] = None
    code: Optional[str] = None
    billable: bool = True
    hourly_rate: Optional[float] = None
    currency: Optional[str] = None
    budget_hours: Optional[float] = None
    active: Optional[bool] = None


class ProjectPatch(BaseModel):
    name: Optional[str] = None
    client_id: Optional[str] = None
    code: Optional[str] = None
    billable: Optional[bool] = None
    hourly_rate: Optional[float] = None
    currency: Optional[str] = None
    budget_hours: Optional[float] = None
    active: Optional[bool] = None


def _name(v: Optional[str], what: str) -> str:
    v = (v or "").strip()
    if not 1 <= len(v) <= 120:
        raise HTTPException(400, f"{what} name must be 1-120 characters")
    return v


async def _client(u: TokenUser, cid: Optional[str]) -> Optional[dict]:
    if not cid:
        return None
    c = await db.clients.find_one({"id": cid, "company_id": u.company_id}, {"_id": 0})
    if not c:
        raise HTTPException(404, "Client not found")
    return c


def _money(data: dict):
    if data.get("hourly_rate") is not None and not 0 <= data["hourly_rate"] <= 1_000_000:
        raise HTTPException(400, "hourly_rate must be 0 or more")
    if data.get("budget_hours") is not None and not 0 <= data["budget_hours"] <= 100_000:
        raise HTTPException(400, "budget_hours must be 0 or more")
    if data.get("currency") is not None:
        data["currency"] = data["currency"].upper()
        if data["currency"] not in CURRENCIES:
            raise HTTPException(400, f"currency must be one of {CURRENCIES}")


@api.get("/clients")
async def list_clients(u: TokenUser = Depends(current_user)):
    return await db.clients.find({"company_id": u.company_id}, {"_id": 0}).sort("name", 1).to_list(5000)


@api.post("/clients")
async def create_client(body: ClientIn, u: TokenUser = Depends(core.require_roles(*MANAGE))):
    doc = {"id": core.gen_id(), "company_id": u.company_id, "name": _name(body.name, "Client"),
           "email": body.email, "notes": (body.notes or "")[:2000] or None, "active": True,
           "created_at": core.now_iso(), "created_by": u.user_id}
    await db.clients.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.patch("/clients/{cid}")
async def update_client(cid: str, body: ClientIn, u: TokenUser = Depends(core.require_roles(*MANAGE))):
    await _client(u, cid)
    upd = {"name": _name(body.name, "Client"), "email": body.email, "notes": (body.notes or "")[:2000] or None}
    if body.active is not None:
        upd["active"] = body.active
    await db.clients.update_one({"id": cid}, {"$set": upd})
    await db.projects.update_many({"company_id": u.company_id, "client_id": cid}, {"$set": {"client_name": upd["name"]}})
    return await _client(u, cid)


@api.get("/projects")
async def list_projects(u: TokenUser = Depends(current_user), include_inactive: bool = False):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if not include_inactive:
        q["active"] = True
    rows = await db.projects.find(q, {"_id": 0}).sort("name", 1).to_list(5000)
    if u.role not in MANAGE:  # rates are commercial information
        for r in rows:
            r.pop("hourly_rate", None)
    return rows


@api.post("/projects")
async def create_project(body: ProjectIn, u: TokenUser = Depends(core.require_roles(*MANAGE))):
    data = body.model_dump()
    _money(data)
    client = await _client(u, body.client_id)
    doc = {"id": core.gen_id(), "company_id": u.company_id, "name": _name(body.name, "Project"),
           "code": (body.code or "").strip()[:30] or None, "client_id": client["id"] if client else None,
           "client_name": client["name"] if client else None, "billable": body.billable,
           "hourly_rate": body.hourly_rate, "currency": data.get("currency") or "INR",
           "budget_hours": body.budget_hours, "active": True, "created_at": core.now_iso(), "created_by": u.user_id}
    await db.projects.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def _project(u: TokenUser, pid: Optional[str], must_be_active: bool = False) -> Optional[dict]:
    if not pid:
        return None
    p = await db.projects.find_one({"id": pid, "company_id": u.company_id}, {"_id": 0})
    if not p:
        raise HTTPException(404, "Project not found")
    if must_be_active and not p.get("active", True):
        raise HTTPException(400, f"Project '{p['name']}' is closed")
    return p


@api.patch("/projects/{pid}")
async def update_project(pid: str, body: ProjectPatch, u: TokenUser = Depends(core.require_roles(*MANAGE))):
    before = await _project(u, pid)
    data = body.model_dump(exclude_unset=True)
    _money(data)
    if "name" in data:
        data["name"] = _name(data["name"], "Project")
    if "client_id" in data:
        client = await _client(u, data["client_id"])
        data["client_name"] = client["name"] if client else None
    await db.projects.update_one({"id": pid}, {"$set": data})
    if "name" in data or "client_id" in data:  # keep denormalised names on open (unlocked) entries current
        await db.time_entries.update_many({"company_id": u.company_id, "project_id": pid, "locked": {"$ne": True}},
                                          {"$set": {"project_name": data.get("name", before["name"]),
                                                    "client_id": data.get("client_id", before.get("client_id")),
                                                    "client_name": data.get("client_name", before.get("client_name"))}})
    await core.audit(u.company_id, "project_updated", u.user_id, None, None, before, data)
    return await _project(u, pid)


class TaskProjectIn(BaseModel):
    project_id: Optional[str] = None


@api.patch("/tasks/{tid}/project")
async def set_task_project(tid: str, body: TaskProjectIn, u: TokenUser = Depends(current_user)):
    t = await db.tasks.find_one({"id": tid, "company_id": u.company_id}, {"_id": 0})
    if not t or not await core.can_view_task(u, t):
        raise HTTPException(404, "Task not found")
    if u.role not in MANAGE and t.get("created_by_user_id") != u.user_id:
        raise HTTPException(403, "Only the task's creator or a manager can change its project")
    p = await _project(u, body.project_id, must_be_active=True)
    await db.tasks.update_one({"id": tid}, {"$set": {"project_id": p["id"] if p else None,
                                                    "project_name": p["name"] if p else None}})
    return {"ok": True, "project_id": p["id"] if p else None}


# ---------- week locks ----------
def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


async def _week_doc(user_id: str, day: str) -> Optional[dict]:
    wk = _monday(date.fromisoformat(day)).isoformat()
    return await db.timesheets.find_one({"user_id": user_id, "week_start": wk,
                                         "status": {"$in": ["submitted", "approved"]}}, {"_id": 0})


async def _enrich_entry(u: TokenUser, doc: dict, extra: dict):
    """TIME_ENTRY_HOOKS: refuse entries in a locked week; attach project, client and billable."""
    locked = await _week_doc(doc["user_id"], doc["date"])
    if locked:
        raise HTTPException(409, f"Your timesheet for the week of {locked['week_start']} is {locked['status']} — "
                                 "ask your approver to send it back to change it")
    task = extra.get("task") or {}
    pid = extra.get("project_id") or task.get("project_id")
    p = await _project(u, pid, must_be_active=True) if pid else None
    if p:
        doc.update({"project_id": p["id"], "project_name": p["name"], "client_id": p.get("client_id"),
                    "client_name": p.get("client_name")})
    billable = extra.get("billable")
    doc["billable"] = bool(p and p.get("billable")) if billable is None else bool(billable)


async def _guard_delete(u: TokenUser, entry: dict):
    if entry.get("locked") or await _week_doc(entry["user_id"], entry["date"]):
        raise HTTPException(409, "This entry is in a submitted or approved timesheet")


advanced.TIME_ENTRY_HOOKS.append(_enrich_entry)
advanced.TIME_DELETE_HOOKS.append(_guard_delete)


# ---------- weekly timesheets ----------
class SubmitIn(BaseModel):
    week_start: Optional[str] = None
    note: Optional[str] = None


class DecideIn(BaseModel):
    approved: bool
    note: Optional[str] = None


@api.post("/timesheets/submit")
async def submit_week(body: SubmitIn, u: TokenUser = Depends(current_user)):
    days = advanced._week_bounds(body.week_start)
    if days[0] > core.today_utc():
        raise HTTPException(400, "You can't submit a future week")
    wk = days[0].isoformat()
    existing = await db.timesheets.find_one({"user_id": u.user_id, "week_start": wk}, {"_id": 0})
    if existing and existing["status"] in ("submitted", "approved"):
        raise HTTPException(409, f"This week is already {existing['status']}")
    running = await advanced._running(u.user_id)
    if running and running["date"] >= wk:
        raise HTTPException(400, "Stop your running timer before submitting")
    sheet = await advanced._timesheet(u.company_id, [u.user_id], days)
    doc = {"id": existing["id"] if existing else core.gen_id(), "company_id": u.company_id, "user_id": u.user_id,
           "week_start": wk, "week_end": days[-1].isoformat(), "status": "submitted",
           "total_minutes": sheet["total_minutes"], "billable_minutes": sheet["billable_minutes"],
           "note": (body.note or "")[:1000] or None, "submitted_at": core.now_iso(),
           "decided_by": None, "decided_at": None, "decision_note": None,
           "history": (existing or {}).get("history", []) + [{"at": core.now_iso(), "status": "submitted"}]}
    await db.timesheets.update_one({"id": doc["id"]}, {"$set": doc}, upsert=True)
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "password_hash": 0})
    for a in (await policies.effective(me)).get("approver_ids") or [me.get("supervisor_id")]:
        if a and a != u.user_id:
            await core.notify(u.company_id, a, "timesheet_submitted",
                              f"{u.name} submitted the timesheet for the week of {wk} ({sheet['total_minutes'] / 60:.1f} h)", None)
    return doc


@api.get("/timesheets")
async def list_timesheets(u: TokenUser = Depends(current_user), status: Optional[str] = None, user_id: Optional[str] = None):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if u.role not in ("hr", "super_admin"):
        allowed = await policies.approvee_ids(u) + [u.user_id]
        if user_id and user_id not in allowed:
            raise HTTPException(403, "Not one of your people")
        q["user_id"] = user_id or {"$in": allowed}
    elif user_id:
        q["user_id"] = user_id
    if status:
        q["status"] = status
    rows = await db.timesheets.find(q, {"_id": 0}).sort("week_start", -1).to_list(2000)
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    for r in rows:
        r["user_name"] = names.get(r["user_id"])
    return rows


@api.post("/timesheets/{sid}/decide")
async def decide_week(sid: str, body: DecideIn, u: TokenUser = Depends(current_user)):
    t = await db.timesheets.find_one({"id": sid, "company_id": u.company_id}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Timesheet not found")
    if not await policies.can_approve(u, t["user_id"]):
        raise HTTPException(403, "You are not an approver for this person")
    if t["status"] != "submitted":
        raise HTTPException(409, f"Timesheet is {t['status']}")
    status = "approved" if body.approved else "rejected"
    res = await db.timesheets.update_one({"id": sid, "status": "submitted"}, {"$set": {
        "status": status, "decided_by": u.user_id, "decided_at": core.now_iso(), "decision_note": body.note,
        "history": t.get("history", []) + [{"at": core.now_iso(), "status": status, "by": u.user_id}]}})
    if not res.modified_count:
        raise HTTPException(409, "Timesheet was decided by someone else")
    await db.time_entries.update_many({"company_id": u.company_id, "user_id": t["user_id"], "date": {"$gte": t["week_start"], "$lte": t["week_end"]}},
                                      {"$set": {"locked": body.approved, "timesheet_id": sid}})
    await core.audit(u.company_id, "timesheet_decided", u.user_id, t["user_id"], None, {"status": "submitted"},
                     {"status": status, "week_start": t["week_start"]}, body.note)
    await core.notify(u.company_id, t["user_id"], "timesheet_decision",
                      f"Your timesheet for the week of {t['week_start']} was {status} by {u.name}"
                      + (f": {body.note}" if body.note else ""), None)
    return {"ok": True, "status": status}


# ---------- billable report ----------
async def _report(u: TokenUser, start: Optional[str], end: Optional[str], project_id: Optional[str],
                  client_id: Optional[str], approved_only: bool) -> dict:
    if u.role not in MANAGE:
        raise HTTPException(403, "Only managers can see project reports")
    s = advanced._parse_day(start, "start") if start else core.today_utc().replace(day=1)
    e = advanced._parse_day(end, "end") if end else core.today_utc()
    if (e - s).days > 370:
        raise HTTPException(400, "Choose a range of up to a year")
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()},
                         "minutes": {"$ne": None}}
    if u.role == "supervisor":
        q["user_id"] = {"$in": await core.supervised_ids(u) + [u.user_id]}
    if project_id:
        q["project_id"] = project_id
    if client_id:
        q["client_id"] = client_id
    if approved_only:
        q["locked"] = True
    entries = await db.time_entries.find(q, {"_id": 0}).to_list(200000)
    projects = {p["id"]: p for p in await db.projects.find({"company_id": u.company_id}, {"_id": 0}).to_list(5000)}
    rows: Dict[str, dict] = {}
    for x in entries:
        pid = x.get("project_id") or ""
        p = projects.get(pid, {})
        r = rows.setdefault(pid, {"project_id": pid or None, "project": p.get("name") or "No project",
                                  "client": p.get("client_name"), "currency": p.get("currency"),
                                  "hourly_rate": p.get("hourly_rate"), "budget_hours": p.get("budget_hours"),
                                  "minutes": 0.0, "billable_minutes": 0.0, "people": set()})
        r["minutes"] += x["minutes"]
        if x.get("billable"):
            r["billable_minutes"] += x["minutes"]
        r["people"].add(x["user_id"])
    out: List[dict] = []
    for r in rows.values():
        r["hours"], r["billable_hours"] = round(r["minutes"] / 60, 2), round(r["billable_minutes"] / 60, 2)
        r["amount"] = round(r["billable_hours"] * r["hourly_rate"], 2) if r["hourly_rate"] else None
        r["people"] = len(r["people"])
        r["budget_used_pct"] = round(100 * r["hours"] / r["budget_hours"]) if r.get("budget_hours") else None
        del r["minutes"], r["billable_minutes"]
        out.append(r)
    out.sort(key=lambda r: (-r["billable_hours"], -r["hours"]))
    totals: Dict[str, float] = {}
    for r in out:
        if r["amount"]:
            totals[r["currency"]] = round(totals.get(r["currency"], 0) + r["amount"], 2)
    return {"start": s.isoformat(), "end": e.isoformat(), "rows": out,
            "total_hours": round(sum(r["hours"] for r in out), 2),
            "billable_hours": round(sum(r["billable_hours"] for r in out), 2), "amount_by_currency": totals}


@api.get("/projects/report")
async def project_report(u: TokenUser = Depends(current_user), start: Optional[str] = None, end: Optional[str] = None,
                         project_id: Optional[str] = None, client_id: Optional[str] = None, approved_only: bool = False):
    return await _report(u, start, end, project_id, client_id, approved_only)


@api.get("/projects/report.csv")
async def project_report_csv(u: TokenUser = Depends(current_user), start: Optional[str] = None, end: Optional[str] = None,
                             project_id: Optional[str] = None, client_id: Optional[str] = None, approved_only: bool = False):
    rep = await _report(u, start, end, project_id, client_id, approved_only)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["client", "project", "hours", "billable_hours", "hourly_rate", "currency", "amount", "people", "budget_used_pct"])
    for r in rep["rows"]:
        w.writerow([advanced._csv_safe(r["client"] or ""), advanced._csv_safe(r["project"]), r["hours"], r["billable_hours"],
                    r["hourly_rate"] or "", r["currency"] or "", r["amount"] or "", r["people"], r["budget_used_pct"] or ""])
    return advanced._csv_response(buf.getvalue(), f"projects_{rep['start']}_{rep['end']}.csv")


async def _ensure_indexes():
    await db.clients.create_index("id", unique=True)
    await db.projects.create_index("id", unique=True)
    await db.projects.create_index([("company_id", 1), ("active", 1)])
    await db.timesheets.create_index("id", unique=True)
    await db.timesheets.create_index([("user_id", 1), ("week_start", 1)], unique=True)
    await db.time_entries.create_index([("company_id", 1), ("project_id", 1), ("date", 1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
