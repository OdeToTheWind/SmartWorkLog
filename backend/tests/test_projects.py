"""Roadmap 2.4 (clients, projects, billable time, weekly approval) and 2.3 (offline sync never duplicates)."""
from datetime import date, timedelta

from conftest import H


def _monday():
    t = date.today()
    return t - timedelta(days=t.weekday())


def test_projects_billable_time_and_report(company):
    c, adm, e1 = company["c"], H(company["admin"]), H(company["emp1"])
    assert c.post("/api/clients", headers=e1, json={"name": "Nope"}).status_code == 403
    cl = c.post("/api/clients", headers=adm, json={"name": "Globex"}).json()
    p = c.post("/api/projects", headers=adm, json={"name": "Website", "client_id": cl["id"], "hourly_rate": 1500,
                                                    "currency": "inr", "budget_hours": 10}).json()
    internal = c.post("/api/projects", headers=adm, json={"name": "Internal", "billable": False}).json()
    assert p["currency"] == "INR" and p["client_name"] == "Globex"
    # employees see projects but not rates
    seen = c.get("/api/projects", headers=e1).json()
    assert {x["name"] for x in seen} == {"Website", "Internal"} and all("hourly_rate" not in x for x in seen)
    today = date.today().isoformat()
    a = c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 120, "project_id": p["id"]}).json()
    assert a["billable"] is True and a["client_name"] == "Globex"
    b = c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 60, "project_id": internal["id"]}).json()
    assert b["billable"] is False
    c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 30, "project_id": p["id"], "billable": False})
    # a task in a project: its timer inherits the project
    tid = c.post("/api/tasks", headers=adm, json={"title": "Fix header", "assigned_to_user_id": company["emp1_id"]}).json()["id"]
    assert c.patch(f"/api/tasks/{tid}/project", headers=adm, json={"project_id": p["id"]}).status_code == 200
    run = c.post("/api/time/start", headers=e1, json={"task_id": tid}).json()
    assert run["project_id"] == p["id"] and run["billable"] is True
    c.post("/api/time/stop", headers=e1, json={})
    rep = c.get("/api/projects/report", headers=adm).json()
    web = next(r for r in rep["rows"] if r["project"] == "Website")
    assert web["billable_hours"] == 2.0 and web["hours"] == 2.5 and web["amount"] == 3000 and web["budget_used_pct"] == 25
    assert rep["amount_by_currency"] == {"INR": 3000}
    assert c.get("/api/projects/report", headers=e1).status_code == 403
    csv_text = c.get("/api/projects/report.csv", headers=adm).text
    assert csv_text.splitlines()[0].startswith("client,project,hours") and "Globex" in csv_text
    sheet = c.get("/api/time/timesheet", headers=e1).json()
    assert sheet["billable_minutes"] >= 120
    # closed projects take no new time
    c.patch(f"/api/projects/{internal['id']}", headers=adm, json={"active": False})
    assert c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 5, "project_id": internal["id"]}).status_code == 400


def test_weekly_timesheet_submit_lock_and_approval(company):
    c, e1, sup1, sup2 = company["c"], H(company["emp1"]), H(company["sup1"]), H(company["sup2"])
    today = date.today().isoformat()
    entry = c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 90}).json()
    sub = c.post("/api/timesheets/submit", headers=e1, json={}).json()
    assert sub["status"] == "submitted" and sub["week_start"] == _monday().isoformat() and sub["total_minutes"] == 90
    assert c.post("/api/timesheets/submit", headers=e1, json={}).status_code == 409
    # locked while submitted
    assert c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 10}).status_code == 409
    assert c.delete(f"/api/time/entries/{entry['id']}", headers=e1).status_code == 409
    # only emp1's approvers can decide
    assert c.post(f"/api/timesheets/{sub['id']}/decide", headers=sup2, json={"approved": True}).status_code == 403
    assert c.post(f"/api/timesheets/{sub['id']}/decide", headers=e1, json={"approved": True}).status_code == 403
    assert [t["id"] for t in c.get("/api/timesheets", headers=sup1).json()] == [sub["id"]]
    assert c.get("/api/timesheets", headers=sup2).json() == []
    # sent back → editable again, resubmit, approve → locked
    assert c.post(f"/api/timesheets/{sub['id']}/decide", headers=sup1, json={"approved": False, "note": "add Friday"}).json()["status"] == "rejected"
    assert c.post("/api/time/entries", headers=e1, json={"date": today, "minutes": 10}).status_code == 200
    sub2 = c.post("/api/timesheets/submit", headers=e1, json={}).json()
    assert sub2["id"] == sub["id"] and sub2["total_minutes"] == 100 and [h["status"] for h in sub2["history"]] == ["submitted", "rejected", "submitted"]
    assert c.post(f"/api/timesheets/{sub['id']}/decide", headers=sup1, json={"approved": True}).json()["status"] == "approved"
    assert c.post(f"/api/timesheets/{sub['id']}/decide", headers=sup1, json={"approved": True}).status_code == 409
    rows = c.get("/api/time/entries", headers=e1).json()
    assert rows and all(r["locked"] for r in rows)
    assert c.post("/api/time/start", headers=e1, json={}).status_code == 409


def test_offline_sync_is_idempotent(company):
    c, e1 = company["c"], H(company["emp1"])
    body = {"id": "dev-7f3a9c2e-0001", "date": date.today().isoformat(), "minutes": 45, "note": "on the train"}
    a = c.post("/api/time/entries", headers=e1, json=body)
    b = c.post("/api/time/entries", headers=e1, json=body)
    assert a.status_code == b.status_code == 200 and a.json()["id"] == "dev-7f3a9c2e-0001" and b.json()["duplicate"] is True
    assert len(c.get("/api/time/entries", headers=e1).json()) == 1
    assert c.post("/api/time/entries", headers=H(company["emp2"]), json=body).status_code == 409  # someone else's id
    assert c.post("/api/time/entries", headers=e1, json={**body, "id": "bad id!"}).status_code == 400
    # daily update written offline yesterday, synced twice today
    upd = {"raw_message": "Worked offline on the report", "client_id": "upd-1234abcd",
           "date": (date.today() - timedelta(days=1)).isoformat()}
    assert c.post("/api/daily-updates", headers=e1, json=upd).json()["ok"] is True
    assert c.post("/api/daily-updates", headers=e1, json=upd).json()["duplicate"] is True
    mine = c.get("/api/daily-updates", headers=e1).json()
    assert len(mine) == 1 and mine[0]["date"] == upd["date"] and mine[0]["synced_late"] is True
    too_old = {**upd, "client_id": "upd-5678abcd", "date": (date.today() - timedelta(days=9)).isoformat()}
    assert c.post("/api/daily-updates", headers=e1, json=too_old).status_code == 400
