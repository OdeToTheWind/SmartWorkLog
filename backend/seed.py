"""Sample data: a realistic small company, built through the normal API functions (so every rule still applies).

Used by the public "Try the demo" button (POST /api/demo/start, roadmap 1.3) and by `python manage.py seed-demo`.
Demo workspaces are flagged `demo: True` with an `expires_at`, and the cleanup job deletes them.
"""
import os
import random
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from fastapi import HTTPException, Request

import server as core

api = core.api
DEMO_ENABLED = os.environ.get("DEMO_ENABLED", "true").lower() == "true"
DEMO_HOURS = int(os.environ.get("DEMO_HOURS", "24"))
_DEMO_STARTS: Dict[str, list] = {}  # ip -> start times (simple in-process rate limit)


def _tu(user: dict) -> core.TokenUser:
    return core.TokenUser(user_id=user["id"], company_id=user["company_id"], role=user["role"],
                          team_id=user.get("team_id"), supervisor_id=user.get("supervisor_id"),
                          name=user["name"], email=user["email"])


PEOPLE = [  # name, role, team, reports to supervisor?
    ("Priya Sharma", "hr", None, False),
    ("Arjun Mehta", "supervisor", "Engineering", False),
    ("Kavya Iyer", "developer", "Engineering", True),
    ("Rohan Das", "developer", "Engineering", True),
    ("Neha Kapoor", "supervisor", "Customer Success", False),
    ("Vikram Rao", "employee", "Customer Success", True),
    ("Sara Thomas", "team_member", "Customer Success", True),
]
TASKS = [  # assignee index (into PEOPLE, -1 = admin), title, priority, status, due in days
    (2, "Ship invoice PDF export", "high", "in_progress", 2),
    (3, "Fix login timeout on Android", "critical", "todo", 0),
    (3, "Upgrade payment SDK", "medium", "blocked", 5),
    (2, "Write API docs for time entries", "low", "todo", 9),
    (5, "Onboard Sunrise Foods (12 seats)", "high", "in_progress", 1),
    (5, "Renewal call: Metro Clinics", "medium", "todo", 3),
    (6, "Update help-centre articles", "low", "done", -1),
    (1, "Sprint planning for January", "medium", "todo", 4),
    (4, "Quarterly NPS survey", "medium", "in_progress", 6),
    (-1, "Review Q1 hiring plan", "high", "todo", 7),
]
UPDATES = [
    (2, "Finished the PDF layout, now wiring totals and GST lines. Should be done tomorrow."),
    (3, "Blocked on the payment SDK — vendor hasn't sent the new keys. Looked into the Android login timeout meanwhile."),
    (5, "Two onboarding calls with Sunrise Foods, imported their staff CSV. Feeling good about go-live."),
    (6, "Closed 14 tickets, refreshed three help articles."),
]


async def seed_workspace(company_name: str, plan: str = "team", demo: bool = False,
                         admin_email: Optional[str] = None, password: Optional[str] = None) -> Tuple[dict, str]:
    """Create a company with people, teams, tasks, updates and two weeks of time entries.
    Returns (company, admin_token)."""
    import advanced
    tag = secrets.token_hex(4)
    password = password or secrets.token_urlsafe(12)
    domain = f"{tag}.demo.example.com" if demo else "example.com"
    reg = await core.register_company(core.RegisterCompanyIn(
        company_name=company_name, admin_name="Asha Admin", plan=plan,
        admin_email=admin_email or f"asha@{domain}", admin_password=password))
    admin = reg["user"]
    cid = admin["company_id"]
    a = _tu(admin)
    flags = {"demo": True, "expires_at": (datetime.now(timezone.utc) + timedelta(hours=DEMO_HOURS)).isoformat(),
             "trial_ends_at": (datetime.now(timezone.utc) + timedelta(hours=DEMO_HOURS)).isoformat()} if demo else {}
    if flags:
        await core.db.companies.update_one({"id": cid}, {"$set": flags})

    teams: Dict[str, str] = {}
    users = []
    sup_of_team: Dict[str, str] = {}
    for name, role, team, reports in PEOPLE:
        if team and team not in teams:
            teams[team] = (await core.create_team(core.CreateTeamIn(name=team), a))["id"]
        first = name.split()[0].lower()
        body = core.CreateUserIn(name=name, email=f"{first}@{domain}" if demo else f"{first}.{tag}@{domain}",
                                 password=secrets.token_urlsafe(12), role=role,
                                 team_id=teams.get(team), supervisor_id=sup_of_team.get(team) if reports else None)
        created = await core.create_user(body, a)
        doc = await core.db.users.find_one({"id": created["id"]}, {"_id": 0, "password_hash": 0})
        users.append(doc)
        if role == "supervisor" and team:
            sup_of_team[team] = doc["id"]
            await core.db.teams.update_one({"id": teams[team]}, {"$set": {"supervisor_id": doc["id"]}})

    def who(i):
        return admin if i == -1 else users[i]

    today = date.today()
    task_ids = []
    for i, title, prio, status, due in TASKS:
        t = await core.create_task(core.TaskIn(title=title, assigned_to_user_id=who(i)["id"],
                                               priority="high" if prio == "critical" else prio,
                                               type="technical" if i in (2, 3) else "operational",
                                               due_date=(today + timedelta(days=due)).isoformat()), a)
        if prio == "critical":  # critical needs the escalation flow; set it directly for sample data
            await core.db.tasks.update_one({"id": t["id"]}, {"$set": {"priority": "critical"}})
        if status != "todo":
            await core.update_task(t["id"], core.TaskUpdateIn(
                status=status, blocker_text="Waiting for vendor keys" if status == "blocked" else None), a)
        task_ids.append((i, t["id"], title))

    for i, text in UPDATES:
        try:
            await core.submit_daily_update(core.DailyUpdateIn(raw_message=text, mood_score=random.choice([3, 4, 4, 5])),
                                           _tu(who(i)))
        except HTTPException:
            pass

    rnd = random.Random(tag)
    for i, tid, title in task_ids:
        person = _tu(who(i))
        for back in range(1, 11):
            d = today - timedelta(days=back)
            if d.weekday() >= 5 or rnd.random() < 0.35:
                continue
            await advanced._create_manual_entry(person, advanced.ManualEntryIn(
                task_id=tid, date=d.isoformat(), minutes=rnd.choice([45, 60, 90, 120, 150, 180])), source="sample")
    company = await core.get_company(cid)
    return company, reg["token"]


@api.post("/demo/start")
async def demo_start(request: Request):
    """Public: create a throw-away sample workspace and sign the visitor in as its admin."""
    if not DEMO_ENABLED:
        raise HTTPException(404, "Demo is not available")
    ip = request.client.host if request.client else "?"
    now = datetime.now(timezone.utc).timestamp()
    recent = [t for t in _DEMO_STARTS.get(ip, []) if now - t < 3600]
    if len(recent) >= 5:
        raise HTTPException(429, "Too many demo workspaces from your network — try again in an hour")
    _DEMO_STARTS[ip] = recent + [now]
    company, token = await seed_workspace("Sunrise Demo Co.", plan="business", demo=True)
    me = await core.db.users.find_one({"company_id": company["id"], "role": "super_admin"}, {"_id": 0, "password_hash": 0})
    return {"token": token, "user": me, "expires_at": company.get("expires_at")}


async def purge_company(cid: str) -> int:
    """Delete every document of one company (demo cleanup / on-prem offboarding)."""
    n = 0
    for name in await core.db.list_collection_names():
        if name in ("companies", "billing_events"):
            continue
        r = await core.db[name].delete_many({"company_id": cid})
        n += r.deleted_count
    await core.db.companies.delete_one({"id": cid})
    return n


async def cleanup_demos():
    now = datetime.now(timezone.utc).isoformat()
    async for c in core.db.companies.find({"demo": True, "expires_at": {"$lt": now}}, {"_id": 0, "id": 1}):
        await purge_company(c["id"])

core.SCHEDULED_JOBS.append((cleanup_demos, {"minute": 23}, "demo_cleanup"))
