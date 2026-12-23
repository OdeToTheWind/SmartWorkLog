"""Shift rosters (roadmap 4.5).

Managers define shifts (start, end, break; a shift may run past midnight) and plan a roster: who works which shift on
which day. A roster is a draft until it is published; people see only published shifts and are told when theirs
change. Approved leave days are never rostered; weekly off days and holidays are flagged. The roster view compares
each shift with attendance (late check-ins past the person's grace period, missed shifts).

Swaps: a person proposes a swap with a colleague, the colleague accepts, a manager approves, then the shifts move.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from pydantic import BaseModel

import server as core
from plans import has_feature
from worklog import policies

api = core.api
TokenUser = core.TokenUser
MANAGERS = ("super_admin", "hr", "supervisor")
_DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_DAYS = 62


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


async def _need(u: TokenUser):
    if not has_feature(await core.get_company(u.company_id), "shifts"):
        raise HTTPException(402, "Shift rosters aren't included in your plan")


def _hm(s: str) -> int:
    try:
        h, m = s.split(":")
        v = int(h) * 60 + int(m)
        assert 0 <= int(h) < 24 and 0 <= int(m) < 60
        return v
    except Exception:
        raise HTTPException(400, f"Time '{s}' must look like 09:30")


def shift_minutes(s: dict) -> int:
    start, end = _hm(s["start"]), _hm(s["end"])
    return ((end - start) % 1440 or 1440) - s.get("break_minutes", 0)


def _range(start: str, end: str):
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise HTTPException(400, "Dates must look like 2026-04-01")
    if e < s or (e - s).days >= MAX_DAYS:
        raise HTTPException(400, f"Choose 1-{MAX_DAYS} days")
    return s, e


# ---------- shift templates ----------
class ShiftIn(BaseModel):
    name: str
    start: str
    end: str
    break_minutes: int = 0
    color: Optional[str] = None
    active: bool = True


def _check_shift(b: ShiftIn):
    if not 1 <= len(b.name.strip()) <= 40:
        raise HTTPException(400, "Name must be 1-40 characters")
    _hm(b.start), _hm(b.end)
    if not 0 <= b.break_minutes <= 240 or shift_minutes(b.model_dump()) < 30:
        raise HTTPException(400, "A shift must be at least 30 minutes after its break")


@api.get("/shifts")
async def list_shifts(u: TokenUser = Depends(core.current_user)):
    rows = await db.shifts.find({"company_id": u.company_id}, {"_id": 0}).sort("start", 1).to_list(100)
    for r in rows:
        r["minutes"] = shift_minutes(r)
        r["overnight"] = _hm(r["end"]) <= _hm(r["start"])
    return rows


@api.post("/shifts")
async def create_shift(body: ShiftIn, u: TokenUser = Depends(core.require_roles("super_admin", "hr"))):
    await _need(u)
    _check_shift(body)
    doc = {"id": core.gen_id(), "company_id": u.company_id, **body.model_dump(), "name": body.name.strip(), "created_at": core.now_iso()}
    await db.shifts.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.patch("/shifts/{sid}")
async def update_shift(sid: str, body: ShiftIn, u: TokenUser = Depends(core.require_roles("super_admin", "hr"))):
    _check_shift(body)
    res = await db.shifts.update_one({"id": sid, "company_id": u.company_id}, {"$set": {**body.model_dump(), "name": body.name.strip()}})
    if not res.matched_count:
        raise HTTPException(404, "Shift not found")
    return await db.shifts.find_one({"id": sid}, {"_id": 0})


# ---------- roster ----------
async def _manageable(u: TokenUser, user_ids: List[str]) -> Dict[str, dict]:
    users = {x["id"]: x for x in await db.users.find({"company_id": u.company_id, "id": {"$in": user_ids}, "active": True},
                                                       {"_id": 0, "password_hash": 0}).to_list(5000)}
    if len(users) != len(set(user_ids)):
        raise HTTPException(404, "Unknown person")
    if u.role not in ("super_admin", "hr"):
        mine = set(await policies.approvee_ids(u))
        if set(user_ids) - mine:
            raise HTTPException(403, "You can only plan shifts for your own people")
    return users


async def _day_flags(user: dict, s: date, e: date) -> Dict[str, str]:
    """{date: 'leave' | 'off' | 'holiday'} for this person."""
    pol = await policies.effective(user)
    off = set(pol.get("weekly_off") or [])
    region = pol.get("holiday_region") or "all"
    flags: Dict[str, str] = {}
    d = s
    while d <= e:
        if _DOW[d.weekday()] in off:
            flags[d.isoformat()] = "off"
        d += timedelta(days=1)
    for h in await db.holidays.find({"company_id": user["company_id"], "date": {"$gte": s.isoformat(), "$lte": e.isoformat()},
                                     "applies_to": {"$in": ["all", region]}}, {"_id": 0, "date": 1}).to_list(500):
        flags[h["date"]] = "holiday"
    async for lv in db.leaves.find({"company_id": user["company_id"], "user_id": user["id"], "status": "approved",
                                    "start_date": {"$lte": e.isoformat()}, "end_date": {"$gte": s.isoformat()}}, {"_id": 0}):
        d = max(s, date.fromisoformat(lv["start_date"][:10]))
        while d <= min(e, date.fromisoformat(lv["end_date"][:10])):
            flags[d.isoformat()] = "leave"
            d += timedelta(days=1)
    return flags


class AssignIn(BaseModel):
    user_ids: List[str]
    dates: List[str]
    shift_id: Optional[str] = None   # None clears those days


@api.post("/roster/assign")
async def assign(body: AssignIn, u: TokenUser = Depends(core.require_roles(*MANAGERS))):
    await _need(u)
    if not body.user_ids or not body.dates or len(body.user_ids) * len(body.dates) > 3000:
        raise HTTPException(400, "Choose people and days (up to 3000 shifts at once)")
    days = sorted({date.fromisoformat(d[:10]) for d in body.dates})
    _range(days[0].isoformat(), days[-1].isoformat())
    users = await _manageable(u, body.user_ids)
    shift = None
    if body.shift_id:
        shift = await db.shifts.find_one({"id": body.shift_id, "company_id": u.company_id, "active": True}, {"_id": 0})
        if not shift:
            raise HTTPException(404, "Shift not found")
    assigned, skipped, warnings = 0, [], []
    for uid, usr in users.items():
        flags = await _day_flags(usr, days[0], days[-1])
        for d in days:
            key = {"company_id": u.company_id, "user_id": uid, "date": d.isoformat()}
            if shift is None:
                await db.roster.delete_one(key)
                continue
            flag = flags.get(d.isoformat())
            if flag == "leave":
                skipped.append({"user": usr["name"], "date": d.isoformat(), "reason": "on approved leave"})
                continue
            if flag:
                warnings.append({"user": usr["name"], "date": d.isoformat(), "reason": "weekly off" if flag == "off" else "holiday"})
            old = await db.roster.find_one(key, {"_id": 0})
            changed = not old or old["shift_id"] != shift["id"]
            await db.roster.update_one(key, {"$set": {**key, "shift_id": shift["id"], "updated_at": core.now_iso(), "updated_by": u.user_id,
                                                      **({"status": "draft"} if changed else {})},
                                             "$setOnInsert": {"id": core.gen_id()}}, upsert=True)
            assigned += 1
    return {"assigned": assigned, "skipped": skipped, "warnings": warnings}


class PublishIn(BaseModel):
    start: str
    end: str
    user_ids: List[str] = []   # empty = everyone you manage


@api.post("/roster/publish")
async def publish(body: PublishIn, u: TokenUser = Depends(core.require_roles(*MANAGERS))):
    await _need(u)
    s, e = _range(body.start, body.end)
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}, "status": "draft"}
    if body.user_ids:
        await _manageable(u, body.user_ids)
        q["user_id"] = {"$in": body.user_ids}
    elif u.role not in ("super_admin", "hr"):
        q["user_id"] = {"$in": await policies.approvee_ids(u)}
    rows = await db.roster.find(q, {"_id": 0, "user_id": 1}).to_list(20000)
    await db.roster.update_many(q, {"$set": {"status": "published", "published_at": core.now_iso()}})
    people = {r["user_id"] for r in rows}
    for uid in people:
        await core.notify(u.company_id, uid, "roster", f"Your shifts for {s.isoformat()} – {e.isoformat()} are published")
    await core.audit(u.company_id, "roster_published", u.user_id, None, None, None, {"start": s.isoformat(), "end": e.isoformat(),
                                                                                    "shifts": len(rows), "people": len(people)})
    return {"published": len(rows), "people": len(people)}


async def _attendance_overlay(company_id: str, rows: List[dict], shifts: Dict[str, dict], users: Dict[str, dict]):
    """Adds `attendance`: on_time | late (minutes) | missed | upcoming | no_record to each roster row."""
    if not rows:
        return
    dates = [r["date"] for r in rows]
    sessions: Dict[tuple, List[dict]] = {}
    async for a in db.attendance.find({"company_id": company_id, "date": {"$gte": min(dates), "$lte": max(dates)},
                                       "user_id": {"$in": list({r["user_id"] for r in rows})}}, {"_id": 0}):
        sessions.setdefault((a["user_id"], a["date"]), []).append(a)
    now = datetime.now(timezone.utc)
    grace_of: Dict[str, int] = {}
    for r in rows:
        sh = shifts.get(r["shift_id"])
        if not sh:
            continue
        try:  # shift times are local to the person
            tz = ZoneInfo(users[r["user_id"]].get("timezone") or "UTC")
        except Exception:
            tz = timezone.utc
        start = datetime.fromisoformat(f"{r['date']}T{sh['start']}:00").replace(tzinfo=tz)
        mine = sorted(sessions.get((r["user_id"], r["date"]), []), key=lambda a: a["check_in_at"])
        if r["user_id"] not in grace_of:
            grace_of[r["user_id"]] = int((await policies.effective(users[r["user_id"]])).get("late_grace_minutes", 10))
        if mine:
            first = datetime.fromisoformat(mine[0]["check_in_at"])
            late = int((first - start).total_seconds() // 60)
            r["attendance"] = {"state": "late", "minutes": late} if late > grace_of[r["user_id"]] else {"state": "on_time"}
        elif start > now:
            r["attendance"] = {"state": "upcoming"}
        else:
            r["attendance"] = {"state": "missed"}


@api.get("/roster")
async def roster(start: str, end: str, team_id: Optional[str] = None, u: TokenUser = Depends(core.require_roles(*MANAGERS))):
    s, e = _range(start, end)
    uq: Dict[str, Any] = {"company_id": u.company_id, "active": True}
    if team_id:
        uq["team_id"] = team_id
    if u.role not in ("super_admin", "hr"):
        uq["id"] = {"$in": await policies.approvee_ids(u)}
    users = {x["id"]: x for x in await db.users.find(uq, {"_id": 0, "password_hash": 0}).sort("name", 1).to_list(5000)}
    rows = await db.roster.find({"company_id": u.company_id, "user_id": {"$in": list(users)},
                                 "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}, {"_id": 0}).to_list(20000)
    shifts = {x["id"]: x for x in await list_shifts(u)}
    await _attendance_overlay(u.company_id, rows, shifts, users)
    people = []
    for uid, usr in users.items():
        people.append({"id": uid, "name": usr["name"], "team_id": usr.get("team_id"), "flags": await _day_flags(usr, s, e)})
    return {"start": s.isoformat(), "end": e.isoformat(), "people": people, "shifts": list(shifts.values()), "roster": rows,
            "drafts": sum(1 for r in rows if r.get("status") == "draft")}


@api.get("/roster/mine")
async def my_roster(start: str, end: str, u: TokenUser = Depends(core.current_user)):
    s, e = _range(start, end)
    rows = await db.roster.find({"company_id": u.company_id, "user_id": u.user_id, "status": "published",
                                 "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}, {"_id": 0}).sort("date", 1).to_list(100)
    shifts = {x["id"]: x for x in await list_shifts(u)}
    for r in rows:
        r["shift"] = shifts.get(r["shift_id"])
    return rows


# ---------- swaps ----------
class SwapIn(BaseModel):
    roster_id: str               # my shift
    with_user_id: str
    their_roster_id: Optional[str] = None   # their shift in return; None = they take mine, I'm off


@api.post("/roster/swaps")
async def propose_swap(body: SwapIn, u: TokenUser = Depends(core.current_user)):
    await _need(u)
    mine = await db.roster.find_one({"id": body.roster_id, "company_id": u.company_id, "user_id": u.user_id, "status": "published"}, {"_id": 0})
    if not mine or mine["date"] < core.today_utc().isoformat():
        raise HTTPException(404, "Shift not found (only upcoming, published shifts can be swapped)")
    other = await db.users.find_one({"id": body.with_user_id, "company_id": u.company_id, "active": True}, {"_id": 0, "id": 1, "name": 1})
    if not other or other["id"] == u.user_id:
        raise HTTPException(404, "Colleague not found")
    theirs = None
    if body.their_roster_id:
        theirs = await db.roster.find_one({"id": body.their_roster_id, "company_id": u.company_id, "user_id": other["id"],
                                           "status": "published"}, {"_id": 0})
        if not theirs:
            raise HTTPException(404, "Their shift not found")
    if await db.roster_swaps.find_one({"company_id": u.company_id, "roster_id": mine["id"], "status": {"$in": ["proposed", "accepted"]}}, {"_id": 1}):
        raise HTTPException(409, "There is already an open swap for this shift")
    doc = {"id": core.gen_id(), "company_id": u.company_id, "from_user_id": u.user_id, "to_user_id": other["id"],
           "roster_id": mine["id"], "their_roster_id": theirs["id"] if theirs else None, "status": "proposed",
           "created_at": core.now_iso(), "history": []}
    await db.roster_swaps.insert_one(doc)
    doc.pop("_id", None)
    await core.notify(u.company_id, other["id"], "roster_swap", "A colleague asked to swap a shift with you")
    return doc


@api.get("/roster/swaps")
async def list_swaps(u: TokenUser = Depends(core.current_user)):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if u.role not in ("super_admin", "hr"):
        ids = [u.user_id] + (await policies.approvee_ids(u) if u.role == "supervisor" else [])
        q["$or"] = [{"from_user_id": {"$in": ids}}, {"to_user_id": {"$in": ids}}]
    return await db.roster_swaps.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)


class SwapActIn(BaseModel):
    action: str   # accept | decline | approve | reject | cancel


@api.post("/roster/swaps/{sid}")
async def act_on_swap(sid: str, body: SwapActIn, u: TokenUser = Depends(core.current_user)):
    sw = await db.roster_swaps.find_one({"id": sid, "company_id": u.company_id}, {"_id": 0})
    if not sw:
        raise HTTPException(404, "Swap not found")
    rules = {"accept": ("proposed", "accepted"), "decline": ("proposed", "declined"), "cancel": ("proposed", "cancelled"),
             "approve": ("accepted", "approved"), "reject": ("accepted", "rejected")}
    if body.action not in rules:
        raise HTTPException(400, f"action must be one of {list(rules)}")
    need, new = rules[body.action]
    if sw["status"] != need:
        raise HTTPException(409, f"Swap is {sw['status']}")
    if body.action in ("accept", "decline") and u.user_id != sw["to_user_id"]:
        raise HTTPException(403, "Only the colleague can answer")
    if body.action == "cancel" and u.user_id != sw["from_user_id"]:
        raise HTTPException(403, "Only who asked can cancel")
    if body.action in ("approve", "reject"):
        for uid in (sw["from_user_id"], sw["to_user_id"]):
            if not await policies.can_approve(u, uid):
                raise HTTPException(403, "A manager of both people approves swaps")
    if body.action == "approve":
        mine = await db.roster.find_one({"id": sw["roster_id"]}, {"_id": 0})
        theirs = await db.roster.find_one({"id": sw["their_roster_id"]}, {"_id": 0}) if sw["their_roster_id"] else None
        if not mine or (sw["their_roster_id"] and not theirs):
            raise HTTPException(409, "The shifts changed meanwhile")
        if theirs and theirs["date"] == mine["date"]:
            # same day: trade the shifts themselves (one shift per person per day stays true throughout)
            await db.roster.update_one({"id": mine["id"]}, {"$set": {"shift_id": theirs["shift_id"], "swapped_with": sw["to_user_id"]}})
            await db.roster.update_one({"id": theirs["id"]}, {"$set": {"shift_id": mine["shift_id"], "swapped_with": sw["from_user_id"]}})
        else:
            if await db.roster.find_one({"company_id": u.company_id, "user_id": sw["to_user_id"], "date": mine["date"]}, {"_id": 1}):
                raise HTTPException(409, "The colleague already has a shift that day")
            if theirs and await db.roster.find_one({"company_id": u.company_id, "user_id": sw["from_user_id"], "date": theirs["date"]}, {"_id": 1}):
                raise HTTPException(409, "You already have a shift on their day")
            await db.roster.update_one({"id": mine["id"]}, {"$set": {"user_id": sw["to_user_id"], "swapped_with": sw["from_user_id"]}})
            if theirs:
                await db.roster.update_one({"id": theirs["id"]}, {"$set": {"user_id": sw["from_user_id"], "swapped_with": sw["to_user_id"]}})
        await core.audit(u.company_id, "roster_swap_approved", u.user_id, None, None, None, {"swap": sid})
    await db.roster_swaps.update_one({"id": sid}, {"$set": {"status": new},
                                                   "$push": {"history": {"status": new, "by": u.user_id, "at": core.now_iso()}}})
    if new == "accepted":
        person = await db.users.find_one({"id": sw["from_user_id"]}, {"_id": 0, "password_hash": 0})
        for aid in await policies.approvers_for(person):
            await core.notify(u.company_id, aid, "roster_swap", "A shift swap is waiting for your approval")
    for uid in {sw["from_user_id"], sw["to_user_id"]} - {u.user_id}:
        await core.notify(u.company_id, uid, "roster_swap", f"Shift swap {new}")
    return await db.roster_swaps.find_one({"id": sid}, {"_id": 0})


async def summary(company_id: str, user_id: str, s: date, e: date) -> Dict[str, Any]:
    """Published shifts in [s, e] — used by the payroll export (roadmap 4.4)."""
    shifts = {x["id"]: x for x in await db.shifts.find({"company_id": company_id}, {"_id": 0}).to_list(100)}
    out = {"shifts": 0, "shift_hours": 0.0, "night_shifts": 0}
    async for r in db.roster.find({"company_id": company_id, "user_id": user_id, "status": "published",
                                   "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}, {"_id": 0}):
        sh = shifts.get(r["shift_id"])
        if sh:
            out["shifts"] += 1
            out["shift_hours"] = round(out["shift_hours"] + shift_minutes(sh) / 60, 2)
            out["night_shifts"] += _hm(sh["end"]) <= _hm(sh["start"])
    return out


async def _ensure_indexes():
    await db.roster.create_index([("company_id", 1), ("user_id", 1), ("date", 1)], unique=True)
    await db.roster_swaps.create_index([("company_id", 1), ("roster_id", 1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
