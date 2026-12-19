"""Tests for plans, work-logging, Jarvis (rule mode, no AI key) and the Ultron autopilot."""
import asyncio
from datetime import datetime, timedelta, timezone

from conftest import H


def run(coro):
    return asyncio.run(coro)


def old_iso(days=0, minutes=0):
    return (datetime.now(timezone.utc) - timedelta(days=days, minutes=minutes)).isoformat()


def mk_task(c, tok, assignee, **kw):
    r = c.post("/api/tasks", headers=H(tok), json={"title": kw.pop("title", "T"), "assigned_to_user_id": assignee, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------- plans ----------
def test_solo_plan_seat_limit_and_features(app_ctx):
    server, c = app_ctx
    r = c.post("/api/auth/register-company", json={"company_name": "Me Inc", "admin_name": "Solo", "admin_email": "solo@me.com",
                                                   "admin_password": "password-123", "plan": "solo"})
    tok = r.json()["token"]
    ws = c.get("/api/workspace", headers=H(tok)).json()
    assert ws["plan"]["key"] == "solo" and ws["plan"]["max_users"] == 1
    r = c.post("/api/users", headers=H(tok), json={"name": "x", "email": "x@me.com", "password": "password-123", "role": "employee"})
    assert r.status_code == 402
    assert c.get("/api/workspace/audit-export.csv", headers=H(tok)).status_code == 402
    # upgrade → allowed
    assert c.patch("/api/workspace/plan", headers=H(tok), json={"plan": "business"}).status_code == 200
    assert c.post("/api/users", headers=H(tok), json={"name": "x", "email": "x@me.com", "password": "password-123", "role": "employee"}).status_code == 200
    csv = c.get("/api/workspace/audit-export.csv", headers=H(tok))
    assert csv.status_code == 200 and "plan_changed" in csv.text


def test_downgrade_blocked_when_too_many_users(company):
    c = company["c"]
    r = c.patch("/api/workspace/plan", headers=H(company["admin"]), json={"plan": "solo"})
    assert r.status_code == 400
    assert c.patch("/api/workspace/plan", headers=H(company["hr"]), json={"plan": "enterprise"}).status_code == 403


def test_retention_requires_enterprise(company):
    c = company["c"]
    assert c.patch("/api/workspace/settings", headers=H(company["admin"]), json={"retention_days": 90}).status_code == 402
    c.patch("/api/workspace/plan", headers=H(company["admin"]), json={"plan": "enterprise"})
    assert c.patch("/api/workspace/settings", headers=H(company["admin"]), json={"retention_days": 90}).json()["settings"]["retention_days"] == 90


# ---------- work-logging ----------
def test_timer_and_manual_entries_and_timesheet(company):
    c, tok = company["c"], company["emp1"]
    t = mk_task(c, tok, company["emp1_id"], title="Write report")
    r = c.post("/api/time/start", headers=H(tok), json={"task_id": t})
    assert r.status_code == 200
    assert c.get("/api/time/running", headers=H(tok)).json()["running"]["task_id"] == t
    assert c.post("/api/time/stop", headers=H(tok), json={}).status_code == 200
    assert c.get("/api/time/running", headers=H(tok)).json()["running"] is None
    today = datetime.now(timezone.utc).date().isoformat()
    assert c.post("/api/time/entries", headers=H(tok), json={"task_id": t, "date": today, "minutes": 90}).status_code == 200
    assert c.post("/api/time/entries", headers=H(tok), json={"date": "2999-01-01", "minutes": 10}).status_code == 400
    ts = c.get("/api/time/timesheet", headers=H(tok)).json()
    assert ts["total_minutes"] >= 90 and ts["rows"][0]["title"] == "Write report"
    csv = c.get("/api/time/export.csv", headers=H(tok))
    assert csv.status_code == 200 and "Write report" in csv.text


def test_timesheet_scoping(company):
    c = company["c"]
    assert c.get("/api/time/timesheet", headers=H(company["emp1"]), params={"user_id": company["emp2_id"]}).status_code == 403
    assert c.get("/api/time/timesheet", headers=H(company["sup1"]), params={"user_id": company["emp2_id"]}).status_code == 403
    assert c.get("/api/time/timesheet", headers=H(company["sup1"]), params={"user_id": company["emp1_id"]}).status_code == 200


def test_auto_timer_on_in_progress_and_stop_on_done(company):
    c, tok = company["c"], company["emp1"]
    t = mk_task(c, tok, company["emp1_id"], title="Auto")
    c.patch(f"/api/tasks/{t}", headers=H(tok), json={"status": "in_progress"})
    running = c.get("/api/time/running", headers=H(tok)).json()["running"]
    assert running and running["task_id"] == t and running["source"] == "auto"
    c.patch(f"/api/tasks/{t}", headers=H(tok), json={"status": "done"})
    assert c.get("/api/time/running", headers=H(tok)).json()["running"] is None


def test_worklog_draft_without_ai(company):
    c, tok = company["c"], company["emp1"]
    today = datetime.now(timezone.utc).date().isoformat()
    t = mk_task(c, tok, company["emp1_id"], title="Draft me")
    c.post("/api/time/entries", headers=H(tok), json={"task_id": t, "date": today, "minutes": 60})
    r = c.post("/api/worklog/draft", headers=H(tok), json={})
    assert r.status_code == 200 and "Draft me" in r.json()["draft"] and r.json()["ai"] is False


# ---------- Jarvis ----------
def test_jarvis_reads_and_proposes_then_human_approves(company):
    c, tok = company["c"], company["sup1"]
    r = c.post("/api/jarvis/chat", headers=H(tok), json={"message": "create task Prepare Q3 deck for emp1 high due 2030-01-15"})
    body = r.json()
    assert r.status_code == 200 and body["mode"] == "rules" and len(body["proposals"]) == 1
    action = body["proposals"][0]
    # nothing created yet
    assert not [t for t in c.get("/api/tasks", headers=H(tok)).json() if t["title"] == "Prepare Q3 deck"]
    # someone else cannot approve it
    assert c.post(f"/api/ai/actions/{action['id']}/approve", headers=H(company["hr"])).status_code == 404
    done = c.post(f"/api/ai/actions/{action['id']}/approve", headers=H(tok)).json()
    assert done["status"] == "done"
    tasks = [t for t in c.get("/api/tasks", headers=H(tok)).json() if t["title"] == "Prepare Q3 deck"]
    assert tasks and tasks[0]["priority"] == "high" and tasks[0]["assigned_to_user_id"] == company["emp1_id"]
    # cannot run twice
    assert c.post(f"/api/ai/actions/{action['id']}/approve", headers=H(tok)).status_code == 409


def test_jarvis_approval_still_enforces_permissions(company):
    c = company["c"]
    # sup1 cannot see emp2 → person resolution fails before anything is proposed
    r = c.post("/api/jarvis/chat", headers=H(company["sup1"]), json={"message": "create task Spy for emp2"}).json()
    assert r["proposals"] == []
    # employee asks to create a task for a teammate → proposal allowed, but execution refused by the core rules
    r = c.post("/api/jarvis/chat", headers=H(company["emp1"]), json={"message": "create task Help out for emp2"}).json()
    assert len(r["proposals"]) == 1
    res = c.post(f"/api/ai/actions/{r['proposals'][0]['id']}/approve", headers=H(company["emp1"])).json()
    assert res["status"] == "failed"


def test_jarvis_my_tasks_and_log_time(company):
    c, tok = company["c"], company["emp1"]
    mk_task(c, tok, company["emp1_id"], title="Visible thing", priority="high")
    r = c.post("/api/jarvis/chat", headers=H(tok), json={"message": "what's on my plate?"}).json()
    assert "Visible thing" in r["reply"]
    r = c.post("/api/jarvis/chat", headers=H(tok), json={"message": "log 45 min on Visible thing"}).json()
    a = r["proposals"][0]
    assert c.post(f"/api/ai/actions/{a['id']}/approve", headers=H(tok)).json()["status"] == "done"
    assert c.get("/api/time/timesheet", headers=H(tok)).json()["total_minutes"] >= 45


# ---------- Autopilot ----------
def test_autopilot_detects_risks_and_scopes_visibility(company):
    server, c = company["server"], company["c"]
    crit = mk_task(c, company["sup1"], company["emp1_id"], title="Prod down", priority="critical")
    overdue = mk_task(c, company["sup2"], company["emp2_id"], title="Late thing", due_date="2020-01-01")
    run(server.db.tasks.update_one({"id": crit}, {"$set": {"updated_at": old_iso(minutes=90)}}))
    run(server.db.users.update_many({}, {"$set": {"created_at": old_iso(days=30)}}))
    cid = run(server.db.users.find_one({"id": company["emp2_id"]}))["company_id"]
    # three old, very low-mood updates → burnout signal; none recently → missed-updates signal
    run(server.db.daily_updates.insert_many([
        {"id": f"d{i}", "company_id": cid, "user_id": company["emp2_id"], "date": f"2020-01-0{i}", "mood_score": 1} for i in range(1, 4)]))
    res = c.post("/api/autopilot/run", headers=H(company["hr"])).json()
    assert res["insights"] >= 3 and res["new_suggestions"] >= 2
    types_hr = {i["type"] for i in c.get("/api/autopilot/insights", headers=H(company["hr"])).json()}
    assert {"sla_breach", "overdue", "burnout_risk", "missed_updates"} <= types_hr
    # employee sees only own, non-sensitive insights
    mine = c.get("/api/autopilot/insights", headers=H(company["emp2"])).json()
    assert mine and all(i["subject_user_id"] == company["emp2_id"] and i["type"] != "burnout_risk" for i in mine)
    # supervisor 1 sees emp1's SLA breach but nothing about emp2
    s1 = c.get("/api/autopilot/insights", headers=H(company["sup1"])).json()
    assert any(i["type"] == "sla_breach" for i in s1) and all(i["subject_user_id"] != company["emp2_id"] for i in s1)
    # suggestion: sup1 can approve the SLA nudge for their report; sup2 has no such suggestion
    sug = [a for a in c.get("/api/ai/actions", headers=H(company["sup1"])).json() if a["type"] == "send_nudge" and a["target_user_id"] == company["emp1_id"]]
    assert sug
    assert c.post(f"/api/ai/actions/{sug[0]['id']}/approve", headers=H(company["sup2"])).status_code == 404
    assert c.post(f"/api/ai/actions/{sug[0]['id']}/approve", headers=H(company["sup1"])).json()["status"] == "done"
    notes = c.get("/api/notifications", headers=H(company["emp1"])).json()
    assert any(n["type"] == "nudge" for n in notes)
    # re-running does not duplicate suggestions; acknowledging resolves the SLA insight
    c.post(f"/api/tasks/{crit}/acknowledge", headers=H(company["emp1"]))
    run(server.db.companies.update_many({}, {"$set": {"autopilot_last_run": None}}))
    res2 = c.post("/api/autopilot/run", headers=H(company["hr"])).json()
    assert res2["auto_resolved"] >= 1
    assert overdue


def test_autopilot_requires_manager_and_cron_secret(company):
    c = company["c"]
    assert c.post("/api/autopilot/run", headers=H(company["emp1"])).status_code == 403
    assert c.post("/api/cron/autopilot").status_code == 401
    assert c.post("/api/cron/autopilot", headers={"X-Make-Secret": "test-make-secret"}).status_code == 200


# ---------- Telegram ----------
def test_telegram_jarvis_and_approve(company):
    c = company["c"]
    c.post("/api/telegram/link", headers=H(company["emp1"]), json={"telegram_chat_id": "4242"})
    hdr = {"X-Telegram-Bot-Api-Secret-Token": "test-tg-secret"}

    def say(text):
        return c.post("/api/telegram/webhook", headers=hdr, json={"message": {"chat": {"id": 4242, "type": "private"}, "from": {}, "text": text}})

    assert say("/jarvis create task Call the bank").status_code == 200
    pending = c.get("/api/ai/actions", headers=H(company["emp1"])).json()
    assert len(pending) == 1
    say(f"/approve {pending[0]['id'][:8]}")
    assert any(t["title"] == "Call the bank" for t in c.get("/api/tasks", headers=H(company["emp1"])).json())
    say("/log 30 meeting notes")
    assert c.get("/api/time/timesheet", headers=H(company["emp1"])).json()["total_minutes"] >= 30
