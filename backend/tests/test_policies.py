"""Roadmap 2.1 (per-team / per-person policies), 2.2 (attendance) and 2.6 (per-person AI allowance)."""
import asyncio

from conftest import H


def test_policy_layers_resolve_person_over_team_over_company(company):
    c, adm = company["c"], H(company["admin"])
    r = c.get("/api/policies/effective", headers=H(company["emp1"])).json()
    assert r["policy"]["workday_hours"] == 8 and r["source"]["workday_hours"] in ("default", "company")
    assert c.patch(f"/api/policies/team/{company['team_id']}", headers=adm, json={"workday_hours": 9}).status_code == 200
    r = c.get("/api/policies/effective", headers=H(company["emp1"])).json()
    assert r["policy"]["workday_hours"] == 9 and r["source"]["workday_hours"] == "team"
    c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm, json={"workday_hours": 4})
    assert c.get("/api/policies/effective", headers=H(company["emp1"])).json()["policy"]["workday_hours"] == 4
    assert c.get("/api/policies/effective", headers=H(company["emp2"])).json()["policy"]["workday_hours"] == 9
    # clearing falls back to the team value
    c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm, json={"clear": ["workday_hours"]})
    assert c.get("/api/policies/effective", headers=H(company["emp1"])).json()["policy"]["workday_hours"] == 9
    # validation and permissions
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm, json={"workday_hours": 30}).status_code == 400
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm, json={"work_modes": ["beach"]}).status_code == 400
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=H(company["sup1"]), json={"workday_hours": 5}).status_code == 403
    assert c.get("/api/policies/effective", headers=H(company["emp1"]), params={"user_id": company["emp2_id"]}).status_code == 403
    assert c.get("/api/policies/effective", headers=H(company["sup1"]), params={"user_id": company["emp1_id"]}).status_code == 200
    assert c.get("/api/policies", headers=adm).json()["teams"][0]["policy"]["workday_hours"] == 9


def test_named_approver_can_decide_leave(company):
    c, adm = company["c"], H(company["admin"])
    # only supervisors / HR / admins may be approvers
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm,
                   json={"approver_ids": [company["dev_id"]]}).status_code == 400
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm,
                   json={"approver_ids": [company["sup2_id"]]}).status_code == 200
    lid = c.post("/api/leaves", headers=H(company["emp1"]), json={"start_date": "2026-03-02", "end_date": "2026-03-03",
                                                                   "leave_type": "casual"}).json()["id"]
    # sup2 is not emp1's supervisor but is named as approver: sees and decides the request
    assert any(x["id"] == lid for x in c.get("/api/leaves", headers=H(company["sup2"])).json())
    assert c.post(f"/api/leaves/{lid}/approve", headers=H(company["sup2"]), json={"approved": True}).status_code == 200
    # an employee can never decide leave
    lid2 = c.post("/api/leaves", headers=H(company["emp2"]), json={"start_date": "2026-03-05", "end_date": "2026-03-05",
                                                                    "leave_type": "casual"}).json()["id"]
    assert c.post(f"/api/leaves/{lid2}/approve", headers=H(company["emp1"]), json={"approved": True}).status_code == 403
    assert c.post(f"/api/leaves/{lid2}/approve", headers=H(company["sup1"]), json={"approved": True}).status_code == 403
    assert c.post(f"/api/leaves/{lid2}/approve", headers=H(company["sup2"]), json={"approved": True}).status_code == 200


def test_attendance_modes_location_consent_and_board(company):
    c, adm, e1 = company["c"], H(company["admin"]), H(company["emp1"])
    assert c.post("/api/attendance/check-out", headers=e1, json={}).status_code == 400
    r = c.post("/api/attendance/check-in", headers=e1,
               json={"mode": "field", "location": {"lat": 12.971598, "lng": 77.594566}, "consent": False})
    assert r.status_code == 200 and r.json()["location"] is None  # no consent → nothing stored
    r = c.post("/api/attendance/check-in", headers=e1,
               json={"mode": "client_site", "location": {"lat": 12.971598, "lng": 77.594566}, "consent": True})
    assert r.json()["location"] == {"lat": 12.972, "lng": 77.595, "accuracy_m": None}  # ~100 m precision
    me = c.get("/api/attendance/me", headers=e1).json()
    assert len(me["sessions"]) == 2 and me["sessions"][0]["close_reason"] == "switched" and me["open"]["mode"] == "client_site"
    assert c.post("/api/attendance/check-out", headers=e1, json={"note": "done"}).status_code == 200
    # policy: office only, location required
    c.patch(f"/api/policies/user/{company['emp2_id']}", headers=adm, json={"work_modes": ["office"], "location_at_checkin": "required"})
    e2 = H(company["emp2"])
    assert c.post("/api/attendance/check-in", headers=e2, json={"mode": "remote"}).status_code == 400
    assert c.post("/api/attendance/check-in", headers=e2, json={"mode": "office"}).status_code == 400
    assert c.post("/api/attendance/check-in", headers=e2, json={"mode": "office", "consent": True,
                                                               "location": {"lat": 1, "lng": 2}}).status_code == 200
    board = c.get("/api/attendance/today", headers=adm).json()
    states = {p["id"]: p["state"] for p in board["people"]}
    assert states[company["emp1_id"]] == "out" and states[company["emp2_id"]] == "in" and board["modes"] == {"office": 1}
    sup = c.get("/api/attendance/today", headers=H(company["sup1"])).json()
    assert [p["id"] for p in sup["people"]] == [company["emp1_id"]]
    assert c.get("/api/attendance/today", headers=e1).status_code == 403
    rows = c.get("/api/attendance", headers=H(company["sup1"])).json()
    assert rows and all("location" not in r for r in rows)  # supervisors never see coordinates
    assert c.get("/api/attendance", headers=H(company["sup1"]), params={"user_id": company["emp2_id"]}).status_code == 403


def test_forgotten_checkout_is_capped_at_workday(company):
    c, server = company["c"], company["server"]
    c.post("/api/attendance/check-in", headers=H(company["emp1"]), json={"mode": "office"})
    asyncio.run(server.db.attendance.update_one({"user_id": company["emp1_id"]},
                                                {"$set": {"check_in_at": "2026-01-01T09:00:00+00:00"}}))
    r = c.post("/api/attendance/check-out", headers=H(company["emp1"]), json={}).json()
    assert r["close_reason"] == "auto_closed" and r["minutes"] == 480


def test_person_ai_allowance(company):
    from worklog import policies
    server = company["server"]
    adm = H(company["admin"])
    eff = company["c"].get("/api/policies/effective", headers=H(company["dev"])).json()
    assert eff["source"]["ai_monthly_allowance"] == "role" and eff["policy"]["ai_monthly_allowance"] == 360  # team plan: 600 × 0.6 for a developer
    company["c"].patch(f"/api/policies/user/{company['dev_id']}", headers=adm, json={"ai_monthly_allowance": 2})
    cid = asyncio.run(server.db.users.find_one({"id": company["dev_id"]}))["company_id"]

    async def burn():
        await policies.consume_person_allowance(cid, company["dev_id"])
        await policies.consume_person_allowance(cid, company["dev_id"])
        try:
            await policies.consume_person_allowance(cid, company["dev_id"])
        except Exception as e:
            return e.status_code
    assert asyncio.run(burn()) == 429
    assert company["c"].get("/api/policies/effective", headers=H(company["dev"])).json()["ai_used_this_month"] == 2
