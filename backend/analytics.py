"""Per-person analytics (roadmap 3.1).

For one person, week by week: hours logged and checked in, billable share, where the time went (projects, task
priority, work mode), tasks finished, blockers reported, mood and how regularly they post updates — plus a few
plain-language observations.

Deliberately not here: rankings, leaderboards of hours, or comparisons between people. Everyone can see their own
numbers; supervisors and approvers see their own people; HR sees everyone. A manager opening someone's page is
written to the audit log.

    GET /api/analytics/person?user_id=&weeks=8
"""
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException

import server as core
from worklog import policies

api = core.api
TokenUser = core.TokenUser


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


async def can_view(u: TokenUser, uid: str) -> bool:
    if uid == u.user_id or u.role in ("hr", "super_admin"):
        return True
    return uid in await policies.approvee_ids(u)


async def person_stats(company_id: str, user: dict, weeks: int) -> Dict[str, Any]:
    uid = user["id"]
    today = core.today_utc()
    first = _monday(today) - timedelta(weeks=weeks - 1)
    span = {"$gte": first.isoformat(), "$lte": today.isoformat()}
    wk_keys = [(first + timedelta(weeks=i)).isoformat() for i in range(weeks)]
    week = {k: {"week": k, "minutes": 0.0, "billable_minutes": 0.0, "attendance_minutes": 0.0, "tasks_done": 0,
                "blockers": 0, "updates": 0, "mood": []} for k in wk_keys}

    def wk(day: str) -> Optional[dict]:
        return week.get(_monday(date.fromisoformat(day[:10])).isoformat())

    by_project: Dict[str, float] = defaultdict(float)
    by_priority: Dict[str, float] = defaultdict(float)
    by_mode: Dict[str, float] = defaultdict(float)
    task_prio = {t["id"]: t.get("priority", "medium") for t in await db.tasks.find(
        {"company_id": company_id, "assigned_to_user_id": uid}, {"_id": 0, "id": 1, "priority": 1}).to_list(5000)}

    async for e in db.time_entries.find({"company_id": company_id, "user_id": uid, "date": span, "minutes": {"$ne": None}}, {"_id": 0}):
        w = wk(e["date"])
        if not w:
            continue
        w["minutes"] += e["minutes"]
        if e.get("billable"):
            w["billable_minutes"] += e["minutes"]
        by_project[e.get("project_name") or "No project"] += e["minutes"]
        by_priority[task_prio.get(e.get("task_id"), "no task") if e.get("task_id") else "no task"] += e["minutes"]
    async for a in db.attendance.find({"company_id": company_id, "user_id": uid, "date": span}, {"_id": 0}):
        w = wk(a["date"])
        if w and a.get("minutes"):
            w["attendance_minutes"] += a["minutes"]
            by_mode[a["mode"]] += a["minutes"]
    async for d in db.daily_updates.find({"company_id": company_id, "user_id": uid, "date": span}, {"_id": 0}):
        w = wk(d["date"])
        if not w:
            continue
        w["updates"] += 1
        if d.get("blocker_text"):
            w["blockers"] += 1
        if d.get("mood_score"):
            w["mood"].append(d["mood_score"])
        w["tasks_done"] += len(d.get("completed_task_ids") or [])
    async for ev in db.audit_log.find({"company_id": company_id, "target_user_id": uid, "action_type": "task_updated",
                                       "timestamp": {"$gte": first.isoformat()}}, {"_id": 0, "timestamp": 1, "new_value": 1}):
        if isinstance(ev.get("new_value"), dict) and ev["new_value"].get("status") == "done":
            w = wk(ev["timestamp"])
            if w:
                w["tasks_done"] += 1

    rows: List[dict] = []
    for k in wk_keys:
        w = week[k]
        rows.append({"week": k, "hours": round(w["minutes"] / 60, 1), "billable_hours": round(w["billable_minutes"] / 60, 1),
                     "attendance_hours": round(w["attendance_minutes"] / 60, 1), "tasks_done": w["tasks_done"],
                     "blockers": w["blockers"], "updates": w["updates"],
                     "mood": round(sum(w["mood"]) / len(w["mood"]), 1) if w["mood"] else None})

    def split(d: Dict[str, float]) -> List[dict]:
        total = sum(d.values()) or 1
        return [{"name": k, "hours": round(v / 60, 1), "pct": round(100 * v / total)} for k, v in sorted(d.items(), key=lambda x: -x[1])]

    open_blocked = await db.tasks.count_documents({"company_id": company_id, "assigned_to_user_id": uid,
                                                   "status": "blocked", "archived": {"$ne": True}})
    pol = await policies.effective(user)
    target = float(pol["workday_hours"]) * (7 - len(pol.get("weekly_off") or []))
    return {"user": {"id": uid, "name": user["name"], "role": user["role"]}, "weeks": rows,
            "focus": {"projects": split(by_project), "priority": split(by_priority), "work_mode": split(by_mode)},
            "open_blocked_tasks": open_blocked, "expected_weekly_hours": round(target, 1),
            "observations": _observations(rows, target, open_blocked)}


def _observations(rows: List[dict], target: float, blocked: int) -> List[str]:
    """Short, neutral notes about the person's own trend (never compared with anyone else)."""
    notes: List[str] = []
    done = rows[:-1] or rows  # the current week is still running
    recent = done[-4:]
    logged = [r["hours"] for r in recent if r["hours"]]
    if logged:
        avg = sum(logged) / len(logged)
        if avg > target * 1.15:
            notes.append(f"Averaging {avg:.0f} h a week over the last {len(logged)} week(s), above the expected {target:.0f} h — worth checking the workload.")
        elif avg < target * 0.5:
            notes.append(f"Logged time ({avg:.0f} h a week) is well under {target:.0f} h — maybe time isn't being tracked, or there's spare capacity.")
    if sum(r["blockers"] for r in recent) >= 3 or blocked >= 2:
        notes.append(f"Blockers keep coming up ({sum(r['blockers'] for r in recent)} in recent updates, {blocked} task(s) blocked now).")
    moods = [r["mood"] for r in recent if r["mood"] is not None]
    if len(moods) >= 2 and moods[-1] <= 2.5 and moods[-1] < moods[0]:
        notes.append("Mood has dipped recently — a quick check-in may help.")
    if recent and sum(r["updates"] for r in rows[-5:]) == 0:  # this week's updates count too
        notes.append("No daily updates in recent weeks.")
    return notes


@api.get("/analytics/person")
async def person(user_id: Optional[str] = None, weeks: int = 8, u: TokenUser = Depends(core.current_user)):
    uid = user_id or u.user_id
    if not await can_view(u, uid):
        raise HTTPException(403, "You can see your own analytics, or your own people's")
    user = await db.users.find_one({"id": uid, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(404, "User not found")
    weeks = max(2, min(weeks, 26))
    if uid != u.user_id:
        await core.audit(u.company_id, "analytics_viewed", u.user_id, uid, None, None, {"weeks": weeks})
    return await person_stats(u.company_id, user, weeks)


@api.get("/analytics/people")
async def people(u: TokenUser = Depends(core.current_user)):
    """Whose analytics this person may open (alphabetical — not a ranking)."""
    if u.role in ("hr", "super_admin"):
        q: Dict[str, Any] = {"company_id": u.company_id, "active": True}
    else:
        q = {"company_id": u.company_id, "active": True, "id": {"$in": await policies.approvee_ids(u) + [u.user_id]}}
    return await db.users.find(q, {"_id": 0, "id": 1, "name": 1, "role": 1}).sort("name", 1).to_list(5000)
