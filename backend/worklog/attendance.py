"""Work mode and attendance (roadmap 2.2).

People check in and out as office / remote / field / client site. Which modes are allowed, and whether a location
is off, optional (asked, with consent) or required, comes from their policy (worklog/policies.py). Locations are
stored only with explicit consent and rounded to about 100 m.

    POST /api/attendance/check-in    {mode, note?, location?: {lat, lng, accuracy?}, consent?}
    POST /api/attendance/check-out   {note?}
    GET  /api/attendance/me          ?start=&end=  your sessions + daily totals
    GET  /api/attendance/today       who is in today and how (managers: their people; HR: everyone)
    GET  /api/attendance             ?start=&end=&user_id=  sessions for people you manage
"""
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

from worklog.common import STARTUP_HOOKS, TokenUser, api, audit, current_user, gen_id, now_iso, today_utc
from worklog.database import db
from worklog import policies

MAX_SESSION_H = 16


class Location(BaseModel):
    lat: float
    lng: float
    accuracy: Optional[float] = None


class CheckInIn(BaseModel):
    mode: str
    note: Optional[str] = None
    location: Optional[Location] = None
    consent: bool = False


class CheckOutIn(BaseModel):
    note: Optional[str] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _minutes(a: str, b: str) -> float:
    return max(0.0, (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60)


async def _open_session(user_id: str) -> Optional[dict]:
    return await db.attendance.find_one({"user_id": user_id, "check_out_at": None}, {"_id": 0})


async def _close(session: dict, note: Optional[str], reason: str) -> dict:
    end = _now()
    start = datetime.fromisoformat(session["check_in_at"])
    if (end - start) > timedelta(hours=MAX_SESSION_H):  # forgotten check-out: close at the workday length
        pol = await policies.effective_for(session["user_id"], session["company_id"])
        end = start + timedelta(hours=float(pol["workday_hours"]))
        reason = "auto_closed"
    upd = {"check_out_at": end.isoformat(), "minutes": round(_minutes(session["check_in_at"], end.isoformat()), 1),
           "close_reason": reason}
    if note:
        upd["note_out"] = note[:500]
    await db.attendance.update_one({"id": session["id"]}, {"$set": upd})
    return {**session, **upd}


@api.post("/attendance/check-in")
async def check_in(body: CheckInIn, u: TokenUser = Depends(current_user)):
    pol = await policies.effective_for(u.user_id, u.company_id)
    if body.mode not in pol["work_modes"]:
        raise HTTPException(400, f"Work mode '{body.mode}' is not allowed for you; choose one of {pol['work_modes']}")
    loc_rule = pol.get("location_at_checkin", "optional")
    location = None
    if loc_rule == "required" and not (body.location and body.consent):
        raise HTTPException(400, "Your policy asks for your location at check-in — allow location sharing to continue")
    if loc_rule != "off" and body.location and body.consent:
        location = {"lat": round(body.location.lat, 3), "lng": round(body.location.lng, 3),
                    "accuracy_m": round(body.location.accuracy) if body.location.accuracy else None}
        if not (-90 <= location["lat"] <= 90 and -180 <= location["lng"] <= 180):
            raise HTTPException(400, "Invalid location")
    running = await _open_session(u.user_id)
    if running:
        await _close(running, None, "switched")
    doc = {"id": gen_id(), "company_id": u.company_id, "user_id": u.user_id, "date": today_utc().isoformat(),
           "mode": body.mode, "check_in_at": now_iso(), "check_out_at": None, "minutes": None,
           "note": (body.note or "")[:500] or None, "location": location, "location_consent": bool(location),
           "created_at": now_iso()}
    await db.attendance.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.post("/attendance/check-out")
async def check_out(body: CheckOutIn, u: TokenUser = Depends(current_user)):
    running = await _open_session(u.user_id)
    if not running:
        raise HTTPException(400, "You are not checked in")
    return await _close(running, body.note, "checked_out")


def _range(start: Optional[str], end: Optional[str], default_days: int = 7):
    try:
        e = date.fromisoformat(end) if end else today_utc()
        s = date.fromisoformat(start) if start else e - timedelta(days=default_days - 1)
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    if s > e or (e - s).days > 92:
        raise HTTPException(400, "Choose a range of up to 92 days")
    return s, e


def summarise(sessions: List[dict]) -> Dict[str, Any]:
    days: Dict[str, Dict[str, Any]] = {}
    for x in sessions:
        d = days.setdefault(x["date"], {"date": x["date"], "minutes": 0.0, "modes": [], "first_in": x["check_in_at"],
                                        "last_out": None, "open": False})
        if x.get("check_out_at"):
            d["minutes"] += x.get("minutes") or 0
            d["last_out"] = max(d["last_out"] or "", x["check_out_at"])
        else:
            d["open"] = True
            d["minutes"] += _minutes(x["check_in_at"], now_iso())
        if x["mode"] not in d["modes"]:
            d["modes"].append(x["mode"])
        d["first_in"] = min(d["first_in"], x["check_in_at"])
    for d in days.values():
        d["minutes"] = round(d["minutes"], 1)
    return {"days": sorted(days.values(), key=lambda d: d["date"]),
            "total_minutes": round(sum(d["minutes"] for d in days.values()), 1)}


@api.get("/attendance/me")
async def my_attendance(start: Optional[str] = None, end: Optional[str] = None, u: TokenUser = Depends(current_user)):
    s, e = _range(start, end)
    rows = await db.attendance.find({"user_id": u.user_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}},
                                    {"_id": 0}).sort("check_in_at", 1).to_list(2000)
    return {"sessions": rows, **summarise(rows), "open": await _open_session(u.user_id),
            "policy": {k: v for k, v in (await policies.effective_for(u.user_id, u.company_id)).items()
                       if k in ("work_modes", "location_at_checkin", "workday_hours")}}


async def _visible_ids(u: TokenUser) -> Optional[List[str]]:
    if u.role in ("hr", "super_admin"):
        return None  # everyone in the company
    ids = await policies.approvee_ids(u)
    if not ids:
        raise HTTPException(403, "Only managers can see other people's attendance")
    return ids


@api.get("/attendance/today")
async def today_board(u: TokenUser = Depends(current_user)):
    ids = await _visible_ids(u)
    uq: Dict[str, Any] = {"company_id": u.company_id, "active": True}
    if ids is not None:
        uq["id"] = {"$in": ids}
    people = await db.users.find(uq, {"_id": 0, "id": 1, "name": 1, "role": 1, "team_id": 1}).to_list(5000)
    today = today_utc().isoformat()
    rows = await db.attendance.find({"company_id": u.company_id, "date": today, "user_id": {"$in": [p["id"] for p in people]}},
                                    {"_id": 0, "location": 0}).to_list(10000)
    on_leave = {x["user_id"] for x in await db.leaves.find(
        {"company_id": u.company_id, "status": "approved", "start_date": {"$lte": today}, "end_date": {"$gte": today}},
        {"_id": 0, "user_id": 1}).to_list(5000)}
    by: Dict[str, List[dict]] = {}
    for r in rows:
        by.setdefault(r["user_id"], []).append(r)
    out = []
    for p in people:
        mine = sorted(by.get(p["id"], []), key=lambda r: r["check_in_at"])
        state = "on_leave" if p["id"] in on_leave else ("in" if any(not r.get("check_out_at") for r in mine)
                                                         else ("out" if mine else "not_in"))
        out.append({**p, "state": state, "mode": mine[-1]["mode"] if mine else None,
                    "first_in": mine[0]["check_in_at"] if mine else None,
                    "minutes": summarise(mine)["total_minutes"] if mine else 0})
    counts = {k: sum(1 for o in out if o["state"] == k) for k in ("in", "out", "not_in", "on_leave")}
    modes = {}
    for o in out:
        if o["state"] == "in":
            modes[o["mode"]] = modes.get(o["mode"], 0) + 1
    return {"date": today, "people": out, "counts": counts, "modes": modes}


@api.get("/attendance")
async def list_attendance(start: Optional[str] = None, end: Optional[str] = None, user_id: Optional[str] = None,
                          u: TokenUser = Depends(current_user)):
    s, e = _range(start, end)
    ids = await _visible_ids(u)
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}
    if user_id:
        if ids is not None and user_id not in ids:
            raise HTTPException(403, "You can only see attendance of people you manage")
        q["user_id"] = user_id
    elif ids is not None:
        q["user_id"] = {"$in": ids}
    rows = await db.attendance.find(q, {"_id": 0}).sort("check_in_at", 1).to_list(20000)
    if u.role not in ("hr", "super_admin"):
        for r in rows:  # supervisors see the mode, not the coordinates
            r.pop("location", None)
    if user_id and user_id != u.user_id:
        await audit(u.company_id, "attendance_viewed", u.user_id, user_id, None, None,
                    {"start": s.isoformat(), "end": e.isoformat()})
    return rows


async def _ensure_indexes():
    await db.attendance.create_index("id", unique=True)
    await db.attendance.create_index([("user_id", 1), ("check_out_at", 1)])
    await db.attendance.create_index([("company_id", 1), ("date", 1)])
    await db.ai_usage_person.create_index([("user_id", 1), ("month", 1)], unique=True)


STARTUP_HOOKS.append(_ensure_indexes)
