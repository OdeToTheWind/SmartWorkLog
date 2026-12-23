"""Tasks: create, list, update, priority escalation, archive, recurring tasks."""
from fastapi import Depends, HTTPException, Query
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
from worklog.config import log
from worklog.database import db
from worklog.common import ArchiveIn, PRIORITIES, PriorityChangeIn, TASK_STATUSES, TASK_UPDATE_HOOKS, TaskIn, TaskUpdateIn, TokenUser, api, audit, can_manage_task, can_view_task, current_user, gen_id, notify, now_iso, require_roles, supervised_ids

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
