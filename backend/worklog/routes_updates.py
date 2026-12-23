"""Daily updates, leave, notifications, audit log, dashboards."""
import re
from fastapi import Depends, HTTPException
from typing import Optional, Dict, Any
from datetime import datetime, timezone, timedelta, date
from worklog.database import db
from worklog.common import DailyUpdateIn, LEAVE_REQUEST_HOOKS, LeaveApproveIn, LeaveIn, TokenUser, api, audit, current_user, gen_id, notify, now_iso, require_roles, supervised_ids, today_utc
from worklog.ai import ai_digest, ai_parse_update
from worklog.routes_tasks import _create_recurring_next
from worklog import policies

# ---------- DAILY UPDATES ----------
@api.post("/daily-updates")
async def submit_daily_update(body: DailyUpdateIn, u: TokenUser = Depends(current_user)):
    if not body.raw_message.strip():
        raise HTTPException(400, "Message is required")
    if body.mood_score is not None and not (1 <= body.mood_score <= 5):
        raise HTTPException(400, "mood_score must be between 1 and 5")
    if body.client_id:
        if not re.match(r"^[A-Za-z0-9_-]{8,64}$", body.client_id):
            raise HTTPException(400, "client_id must be 8-64 letters, digits, - or _")
        dup = await db.daily_updates.find_one({"company_id": u.company_id, "user_id": u.user_id, "client_id": body.client_id},
                                              {"_id": 0})
        if dup:
            return {"ok": True, "duplicate": True, "ai_reply": dup.get("ai_reply"), "summary": dup.get("ai_summary"),
                    "streak": (await db.users.find_one({"id": u.user_id}, {"_id": 0, "streak_count": 1}) or {}).get("streak_count", 0)}
    today = today_utc().isoformat()
    is_today = True
    if body.date and body.date[:10] != today:
        try:
            d = date.fromisoformat(body.date[:10])
        except ValueError:
            raise HTTPException(400, "date must be YYYY-MM-DD")
        if not today_utc() - timedelta(days=3) <= d < today_utc():
            raise HTTPException(400, "An offline update can be dated today or up to 3 days back")
        today, is_today = d.isoformat(), False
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
        "answers": {str(k)[:40]: str(v)[:2000] for k, v in list(body.answers.items())[:10]},
        "completed_task_ids": body.completed_task_ids, "in_progress_task_ids": body.in_progress_task_ids,
        "blocker_text": body.blocker_text, "mood_score": body.mood_score or ai["mood_score"],
        "urgency": ai["urgency"], "ai_summary": ai["summary"], "ai_reply": ai["ai_reply"],
        "language": ai["language"], "submitted_at": now_iso(), "client_id": body.client_id,
        "synced_late": not is_today,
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
    # Streak: only the first update of the day counts (a late offline update for an earlier day leaves it alone)
    if not is_today:
        user_doc = await db.users.find_one({"id": u.user_id}, {"_id": 0})
        return {"ok": True, "ai_reply": ai["ai_reply"], "summary": ai["summary"], "streak": user_doc.get("streak_count", 0)}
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
    for hook in LEAVE_REQUEST_HOOKS:
        extra = await hook(doc, u)
        if extra:
            doc.update(extra)
    await db.leaves.insert_one(doc)
    user_doc = await db.users.find_one({"id": u.user_id}, {"_id": 0, "password_hash": 0})
    approvers = set((await policies.effective(user_doc)).get("approver_ids") or [])
    if user_doc.get("supervisor_id"):
        approvers.add(user_doc["supervisor_id"])
    for a in (approvers - {u.user_id}) if doc["status"] == "pending" else ():
        await notify(u.company_id, a, "leave_requested", f"{u.name} requested leave {body.start_date} → {body.end_date}", None)
    doc.pop("_id", None)
    return doc

@api.get("/leaves")
async def list_leaves(u: TokenUser = Depends(current_user)):
    q = {"company_id": u.company_id}
    if u.role not in ("hr", "super_admin"):
        # your own leave, plus leave you may decide (reports and people whose policy names you as approver)
        q["user_id"] = {"$in": await policies.approvee_ids(u) + [u.user_id]}
    items = await db.leaves.find(q, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items

@api.post("/leaves/{lid}/approve")
async def approve_leave(lid: str, body: LeaveApproveIn, u: TokenUser = Depends(current_user)):
    leave = await db.leaves.find_one({"id": lid, "company_id": u.company_id}, {"_id": 0})
    if not leave:
        raise HTTPException(404, "Leave not found")
    if leave["user_id"] == u.user_id:
        raise HTTPException(403, "You cannot approve your own leave")
    if not await policies.can_approve(u, leave["user_id"]):
        raise HTTPException(403, "You can only decide leave for your own reports or people you approve for")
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
