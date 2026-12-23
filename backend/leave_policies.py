"""Leave policies (roadmap 2.5): leave types, yearly balances, carry-forward and holiday calendars.

- Leave types (HR): yearly days, carry-forward cap, paid or unpaid, needs approval or not. Matches the setup kit's
  leave-types.csv, which can be imported as is.
- Holidays (HR): date, name and where they apply — "all" or a region / office name. A person's region comes from
  their policy (`holiday_region`, set per company, team or person in worklog/policies.py). Holidays and the person's
  weekly off days are not counted as leave days.
- Balances per person, type and calendar year: yearly days + carried forward + HR adjustments − approved − pending.
  Requests beyond the balance of a paid, limited type are refused. Types that need no approval are approved at once.
- Carry-forward: at the start of each year (scheduled, and on demand by HR) unused days move into the new year up to
  the type's cap. It is stored, so running it twice changes nothing.

Until a company sets up at least one leave type, leave works as before (free-text type, no balances).
"""
import csv
import io
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

import server as core
from worklog import policies

api = core.api
TokenUser = core.TokenUser
current_user = core.current_user
HR = ("super_admin", "hr")
_DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _code(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")[:40]


def _yes(v: Any) -> bool:
    return str(v).strip().lower() in ("yes", "y", "true", "1")


# ---------- leave types ----------
class LeaveTypeIn(BaseModel):
    name: str
    days_per_year: float = 0
    carry_forward_max: float = 0
    needs_approval: bool = True
    paid: bool = True
    active: bool = True


def _check_type(body: LeaveTypeIn):
    if not 1 <= len(body.name.strip()) <= 60:
        raise HTTPException(400, "Name must be 1-60 characters")
    if not 0 <= body.days_per_year <= 366 or not 0 <= body.carry_forward_max <= 366:
        raise HTTPException(400, "Days must be between 0 and 366")


async def _types(company_id: str, active_only: bool = True) -> List[dict]:
    q: Dict[str, Any] = {"company_id": company_id}
    if active_only:
        q["active"] = True
    return await db.leave_types.find(q, {"_id": 0}).sort("name", 1).to_list(200)


@api.get("/leave-types")
async def list_leave_types(u: TokenUser = Depends(current_user)):
    return await _types(u.company_id, active_only=u.role not in HR)


async def _upsert_type(u: TokenUser, body: LeaveTypeIn) -> dict:
    _check_type(body)
    code = _code(body.name)
    doc = {"company_id": u.company_id, "code": code, "name": body.name.strip(), "days_per_year": body.days_per_year,
           "carry_forward_max": body.carry_forward_max, "needs_approval": body.needs_approval, "paid": body.paid,
           "active": body.active, "updated_at": core.now_iso()}
    before = await db.leave_types.find_one({"company_id": u.company_id, "code": code}, {"_id": 0})
    await db.leave_types.update_one({"company_id": u.company_id, "code": code},
                                     {"$set": doc, "$setOnInsert": {"id": core.gen_id(), "created_at": core.now_iso()}},
                                     upsert=True)
    await core.audit(u.company_id, "leave_type_saved", u.user_id, None, None, before, doc)
    return await db.leave_types.find_one({"company_id": u.company_id, "code": code}, {"_id": 0})


@api.post("/leave-types")
async def save_leave_type(body: LeaveTypeIn, u: TokenUser = Depends(core.require_roles(*HR))):
    """Create or update (by name) a leave type."""
    return await _upsert_type(u, body)


class CsvIn(BaseModel):
    csv: str


def _rows(text: str, required: List[str]) -> List[dict]:
    if len(text) > 200_000:
        raise HTTPException(400, "CSV too large")
    reader = csv.DictReader(io.StringIO(text.strip()))
    cols = [c.strip() for c in (reader.fieldnames or [])]
    missing = [c for c in required if c not in cols]
    if missing:
        raise HTTPException(400, f"CSV needs the columns: {', '.join(required)} (missing {', '.join(missing)})")
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in reader]


@api.post("/leave-types/import")
async def import_leave_types(body: CsvIn, u: TokenUser = Depends(core.require_roles(*HR))):
    """The setup kit's leave-types.csv: leave_type,days_per_year,carry_forward_max,needs_approval,paid"""
    out, errors = [], []
    for i, r in enumerate(_rows(body.csv, ["leave_type", "days_per_year"]), start=2):
        try:
            t = LeaveTypeIn(name=r["leave_type"], days_per_year=float(r.get("days_per_year") or 0),
                            carry_forward_max=float(r.get("carry_forward_max") or 0),
                            needs_approval=_yes(r.get("needs_approval", "yes")), paid=_yes(r.get("paid", "yes")))
            out.append(await _upsert_type(u, t))
        except (HTTPException, ValueError) as e:
            errors.append({"row": i, "error": getattr(e, "detail", str(e))})
    return {"saved": len(out), "errors": errors}


# ---------- holidays ----------
class HolidayIn(BaseModel):
    date: str
    name: str
    applies_to: str = "all"


def _day(s: str) -> date:
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise HTTPException(400, f"Bad date {s!r} (use YYYY-MM-DD)")


async def _save_holiday(u: TokenUser, h: HolidayIn) -> dict:
    d = _day(h.date)
    if not 1 <= len(h.name.strip()) <= 80:
        raise HTTPException(400, "Holiday name must be 1-80 characters")
    region = (h.applies_to or "all").strip() or "all"
    doc = {"company_id": u.company_id, "date": d.isoformat(), "name": h.name.strip(), "applies_to": region}
    await db.holidays.update_one({"company_id": u.company_id, "date": doc["date"], "applies_to": region},
                                 {"$set": doc, "$setOnInsert": {"id": core.gen_id()}}, upsert=True)
    return await db.holidays.find_one({"company_id": u.company_id, "date": doc["date"], "applies_to": region}, {"_id": 0})


@api.get("/holidays")
async def list_holidays(u: TokenUser = Depends(current_user), year: Optional[int] = None, mine: bool = False):
    y = year or core.today_utc().year
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": f"{y}-01-01", "$lte": f"{y}-12-31"}}
    if mine or u.role not in HR:
        region = (await policies.effective_for(u.user_id, u.company_id)).get("holiday_region") or "all"
        q["applies_to"] = {"$in": ["all", region]}
    return await db.holidays.find(q, {"_id": 0}).sort("date", 1).to_list(1000)


@api.post("/holidays")
async def add_holiday(body: HolidayIn, u: TokenUser = Depends(core.require_roles(*HR))):
    return await _save_holiday(u, body)


@api.post("/holidays/import")
async def import_holidays(body: CsvIn, u: TokenUser = Depends(core.require_roles(*HR))):
    """The setup kit's leave-holidays.csv: date,name,applies_to"""
    n, errors = 0, []
    for i, r in enumerate(_rows(body.csv, ["date", "name"]), start=2):
        try:
            await _save_holiday(u, HolidayIn(date=r["date"], name=r["name"], applies_to=r.get("applies_to") or "all"))
            n += 1
        except HTTPException as e:
            errors.append({"row": i, "error": e.detail})
    return {"saved": n, "errors": errors}


@api.delete("/holidays/{hid}")
async def delete_holiday(hid: str, u: TokenUser = Depends(core.require_roles(*HR))):
    res = await db.holidays.delete_one({"id": hid, "company_id": u.company_id})
    if not res.deleted_count:
        raise HTTPException(404, "Holiday not found")
    return {"ok": True}


# ---------- counting days ----------
async def leave_days(user: dict, start: date, end: date) -> float:
    """Working days in [start, end] for this person: weekly off days and their holidays are not counted."""
    pol = await policies.effective(user)
    off = set(pol.get("weekly_off") or [])
    region = pol.get("holiday_region") or "all"
    hol = {h["date"] for h in await db.holidays.find(
        {"company_id": user["company_id"], "date": {"$gte": start.isoformat(), "$lte": end.isoformat()},
         "applies_to": {"$in": ["all", region]}}, {"_id": 0, "date": 1}).to_list(1000)}
    n, d = 0, start
    while d <= end:
        if _DOW[d.weekday()] not in off and d.isoformat() not in hol:
            n += 1
        d += timedelta(days=1)
    return float(n)


def _type_for(types: List[dict], requested: str) -> Optional[dict]:
    key = _code(requested or "")
    return next((t for t in types if t["code"] == key or t["name"].lower() == (requested or "").strip().lower()), None)


async def _balance(company_id: str, user_id: str, t: dict, year: int) -> Dict[str, float]:
    span = {"$gte": f"{year}-01-01", "$lte": f"{year}-12-31"}
    used = pending = 0.0
    async for lv in db.leaves.find({"company_id": company_id, "user_id": user_id, "leave_type_code": t["code"],
                                    "start_date": span, "status": {"$in": ["approved", "pending"]}}, {"_id": 0}):
        if lv["status"] == "approved":
            used += lv.get("days") or 0
        else:
            pending += lv.get("days") or 0
    carry = await db.leave_carry.find_one({"company_id": company_id, "user_id": user_id, "code": t["code"], "year": year},
                                          {"_id": 0, "days": 1})
    adj = sum(a["days"] for a in await db.leave_adjustments.find(
        {"company_id": company_id, "user_id": user_id, "code": t["code"], "year": year}, {"_id": 0, "days": 1}).to_list(500))
    quota = float(t.get("days_per_year") or 0)
    carried = float((carry or {}).get("days", 0))
    available = quota + carried + adj - used - pending
    return {"quota": quota, "carried": carried, "adjustments": round(adj, 2), "used": used, "pending": pending,
            "available": round(available, 2), "limited": bool(t.get("paid") and quota > 0)}


# ---------- hooks into the core leave flow ----------
async def _on_request(doc: dict, u: TokenUser) -> Optional[dict]:
    user = await db.users.find_one({"id": u.user_id, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    sd, ed = date.fromisoformat(doc["start_date"]), date.fromisoformat(doc["end_date"])
    if (ed - sd).days > 366:
        raise HTTPException(400, "A leave request can cover at most a year")
    days = await leave_days(user, sd, ed)
    if days == 0:
        raise HTTPException(400, "Those dates are all weekly off days or holidays — no leave needed")
    types = await _types(u.company_id)
    if not types:
        return {"days": days}  # leave policies not set up: behave as before
    t = _type_for(types, doc.get("leave_type"))
    if not t:
        raise HTTPException(400, f"Choose a leave type: {', '.join(x['name'] for x in types)}")
    if sd.year != ed.year:
        raise HTTPException(400, "Split leave that crosses the new year into two requests")
    extra: Dict[str, Any] = {"days": days, "leave_type": t["name"], "leave_type_code": t["code"], "paid": t["paid"]}
    bal = await _balance(u.company_id, u.user_id, t, sd.year)
    if bal["limited"] and days > bal["available"]:
        raise HTTPException(400, f"Not enough {t['name']}: you asked for {days:g} day(s), {bal['available']:g} available")
    if not t.get("needs_approval"):
        extra.update({"status": "approved", "approved_by": None, "approval_note": "No approval needed for this type",
                      "decided_at": core.now_iso()})
    return extra


core.LEAVE_REQUEST_HOOKS.append(_on_request)


# ---------- balances, adjustments, carry-forward ----------
@api.get("/leave/balances")
async def balances(u: TokenUser = Depends(current_user), user_id: Optional[str] = None, year: Optional[int] = None):
    uid = user_id or u.user_id
    if uid != u.user_id and u.role not in HR and uid not in await policies.approvee_ids(u):
        raise HTTPException(403, "You can only see your own balances or your people's")
    y = year or core.today_utc().year
    out = []
    for t in await _types(u.company_id):
        out.append({"code": t["code"], "name": t["name"], "paid": t["paid"], "needs_approval": t["needs_approval"],
                    **(await _balance(u.company_id, uid, t, y))})
    return {"user_id": uid, "year": y, "types": out}


class AdjustIn(BaseModel):
    user_id: str
    leave_type: str
    days: float
    reason: str
    year: Optional[int] = None


@api.post("/leave/adjustments")
async def adjust(body: AdjustIn, u: TokenUser = Depends(core.require_roles(*HR))):
    """Add or remove days (e.g. opening balances when moving from another system, comp-offs)."""
    if not await db.users.find_one({"id": body.user_id, "company_id": u.company_id}, {"_id": 1}):
        raise HTTPException(404, "User not found")
    t = _type_for(await _types(u.company_id, active_only=False), body.leave_type)
    if not t:
        raise HTTPException(404, "Leave type not found")
    if not -366 <= body.days <= 366 or body.days == 0 or not body.reason.strip():
        raise HTTPException(400, "Give a non-zero number of days and a reason")
    doc = {"id": core.gen_id(), "company_id": u.company_id, "user_id": body.user_id, "code": t["code"],
           "year": body.year or core.today_utc().year, "days": body.days, "reason": body.reason.strip()[:300],
           "by": u.user_id, "at": core.now_iso()}
    await db.leave_adjustments.insert_one(doc)
    await core.audit(u.company_id, "leave_adjusted", u.user_id, body.user_id, None, None,
                     {k: doc[k] for k in ("code", "year", "days", "reason")})
    doc.pop("_id", None)
    return doc


async def carry_forward(company_id: str, year: int) -> int:
    """Move unused days of `year - 1` into `year`, capped per type. Idempotent."""
    n = 0
    types = [t for t in await _types(company_id) if t.get("carry_forward_max")]
    if not types:
        return 0
    async for user in db.users.find({"company_id": company_id, "active": True}, {"_id": 0, "id": 1}):
        for t in types:
            if await db.leave_carry.find_one({"company_id": company_id, "user_id": user["id"], "code": t["code"], "year": year}):
                continue
            left = (await _balance(company_id, user["id"], t, year - 1))["available"]
            days = max(0.0, min(float(t["carry_forward_max"]), left))
            await db.leave_carry.insert_one({"company_id": company_id, "user_id": user["id"], "code": t["code"],
                                             "year": year, "days": days, "from_year": year - 1, "at": core.now_iso()})
            n += 1
    return n


class CarryIn(BaseModel):
    year: Optional[int] = None


@api.post("/leave/carry-forward")
async def run_carry(body: CarryIn, u: TokenUser = Depends(core.require_roles(*HR))):
    y = body.year or core.today_utc().year
    n = await carry_forward(u.company_id, y)
    await core.audit(u.company_id, "leave_carried_forward", u.user_id, None, None, None, {"year": y, "records": n})
    return {"year": y, "records": n}


async def _scheduled_carry():
    if core.today_utc().timetuple().tm_yday > 7:  # first week of January only
        return
    async for c in db.companies.find({}, {"_id": 0, "id": 1}):
        await carry_forward(c["id"], core.today_utc().year)


async def _ensure_indexes():
    await db.leave_types.create_index([("company_id", 1), ("code", 1)], unique=True)
    await db.holidays.create_index([("company_id", 1), ("date", 1), ("applies_to", 1)], unique=True)
    await db.leave_carry.create_index([("company_id", 1), ("user_id", 1), ("code", 1), ("year", 1)], unique=True)
    await db.leave_adjustments.create_index([("company_id", 1), ("user_id", 1), ("year", 1)])
    await db.leaves.create_index([("company_id", 1), ("user_id", 1), ("leave_type_code", 1), ("start_date", 1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
core.SCHEDULED_JOBS.append((_scheduled_carry, {"hour": 0, "minute": 31}, "leave_carry_forward"))
