"""Roadmap 4.1 perks, 4.2 white-label partners, 4.4 payroll, 4.5 shifts, 4.6 goals and reviews."""
import asyncio
import sys
from datetime import date, timedelta

from conftest import H

NOV = [date(2026, 11, d) for d in range(1, 31)]


def _db(company):
    return company["server"].db


def _set(company, **fields):
    asyncio.run(_db(company).companies.update_one({}, {"$set": fields}))


def _future_monday():
    d = date(date.today().year + 1, 3, 1)
    return d + timedelta(days=(7 - d.weekday()) % 7)


# ---------------------------------------------------------------- 4.1 perks
def test_perks_accrual_claims_and_ai_credits(company):
    c, hr, e1, sup1 = company["c"], H(company["hr"]), H(company["emp1"]), H(company["sup1"])
    meal = {"name": "Meal card", "kind": "meal", "unit": "INR", "monthly_amount": 2000, "cap": 3000, "roles": ["employee"]}
    assert c.post("/api/perks/types", headers=hr, json=meal).status_code == 402  # team plan
    _set(company, plan="business")
    assert c.post("/api/perks/types", headers=e1, json=meal).status_code == 403
    meal_id = c.post("/api/perks/types", headers=hr, json=meal).json()["id"]
    net = c.post("/api/perks/types", headers=hr, json={"name": "Internet", "kind": "internet", "unit": "INR", "monthly_amount": 500,
                                                       "carry_over": False}).json()["id"]
    assert c.post("/api/perks/accrue", headers=hr, params={"month": "2026-11"}).json()["credited"] > 0
    again = c.post("/api/perks/accrue", headers=hr, params={"month": "2026-11"}).json()
    assert again == {"credited": 0, "lapsed": 0}  # running twice changes nothing
    c.post("/api/perks/accrue", headers=hr, params={"month": "2026-12"})
    mine = {r["perk"]["name"]: r["balance"] for r in c.get("/api/perks/me", headers=e1).json()["perks"]}
    assert mine == {"Meal card": 3000.0, "Internet": 500.0}  # meal capped at 3000; internet lapsed, then re-credited
    assert "Meal card" not in {r["perk"]["name"] for r in c.get("/api/perks/me", headers=H(company["sup1"])).json()["perks"]}
    # claims: over balance refused; approver approves; balance drops once
    today = date.today().isoformat()
    assert c.post("/api/perks/claims", headers=e1, json={"perk_id": meal_id, "amount": 5000, "date": today, "note": "Lunch"}).status_code == 400
    cl = c.post("/api/perks/claims", headers=e1, json={"perk_id": meal_id, "amount": 450, "date": today, "note": "Team lunch"}).json()
    assert c.post(f"/api/perks/claims/{cl['id']}/decide", headers=e1, json={"approve": True}).status_code == 403
    assert c.post(f"/api/perks/claims/{cl['id']}/decide", headers=H(company["sup2"]), json={"approve": True}).status_code == 403
    assert c.post(f"/api/perks/claims/{cl['id']}/decide", headers=sup1, json={"approve": True}).json()["status"] == "approved"
    assert c.post(f"/api/perks/claims/{cl['id']}/decide", headers=sup1, json={"approve": True}).status_code == 409
    assert {r["perk"]["name"]: r["balance"] for r in c.get("/api/perks/me", headers=e1).json()["perks"]}["Meal card"] == 2550.0
    perks = sys.modules["perks"]
    assert asyncio.run(perks.reimbursements(asyncio.run(_company_id(company)), today[:7]))[company["emp1_id"]] == {"INR": 450.0}
    assert net
    # AI credits cover requests beyond the monthly allowance
    from fastapi import HTTPException
    from worklog import policies
    assert c.patch(f"/api/policies/user/{company['emp1_id']}", headers=H(company["admin"]), json={"ai_monthly_allowance": 0}).status_code == 200
    cid = asyncio.run(_company_id(company))
    try:
        asyncio.run(policies.consume_person_allowance(cid, company["emp1_id"]))
        raise AssertionError("should be over the allowance")
    except HTTPException as e:
        assert e.status_code == 429
    c.post("/api/perks/types", headers=hr, json={"name": "AI credits", "kind": "ai_credits", "unit": "credits", "monthly_amount": 2})
    c.post("/api/perks/accrue", headers=hr)
    asyncio.run(policies.consume_person_allowance(cid, company["emp1_id"]))
    asyncio.run(policies.consume_person_allowance(cid, company["emp1_id"]))
    try:
        asyncio.run(policies.consume_person_allowance(cid, company["emp1_id"]))
        raise AssertionError("credits should be used up")
    except HTTPException as e:
        assert e.status_code == 429


async def _company_id(company):
    return (await company["server"].db.companies.find_one({}, {"_id": 0, "id": 1}))["id"]


# ---------------------------------------------------------------- 4.5 shifts
def test_roster_assign_publish_lateness_and_swaps(company):
    c, hr, sup1, e1, e2 = company["c"], H(company["hr"]), H(company["sup1"]), H(company["emp1"]), H(company["emp2"])
    _set(company, plan="business")
    day = c.post("/api/shifts", headers=hr, json={"name": "Day", "start": "09:00", "end": "18:00", "break_minutes": 60}).json()
    night = c.post("/api/shifts", headers=hr, json={"name": "Night", "start": "22:00", "end": "06:00"}).json()
    assert {s["name"]: (s["minutes"], s["overnight"]) for s in c.get("/api/shifts", headers=e1).json()} == {"Day": (480, False), "Night": (480, True)}
    assert c.post("/api/shifts", headers=hr, json={"name": "Bad", "start": "25:00", "end": "06:00"}).status_code == 400
    cid = asyncio.run(_company_id(company))
    asyncio.run(_db(company).leaves.insert_one({"id": "lv1", "company_id": cid, "user_id": company["emp1_id"], "start_date": "2026-11-04",
                                                "end_date": "2026-11-04", "status": "approved", "leave_type": "Casual", "days": 1}))
    days = ["2026-11-02", "2026-11-04", "2026-11-07"]
    assert c.post("/api/roster/assign", headers=sup1, json={"user_ids": [company["emp2_id"]], "dates": days, "shift_id": day["id"]}).status_code == 403
    r = c.post("/api/roster/assign", headers=sup1, json={"user_ids": [company["emp1_id"]], "dates": days, "shift_id": day["id"]}).json()
    assert r["assigned"] == 2 and r["skipped"][0]["date"] == "2026-11-04" and r["warnings"][0]["reason"] == "weekly off"
    assert c.get("/api/roster/mine", headers=e1, params={"start": "2026-11-01", "end": "2026-11-30"}).json() == []  # drafts are hidden
    assert c.post("/api/roster/publish", headers=sup1, json={"start": "2026-11-01", "end": "2026-11-30"}).json() == {"published": 2, "people": 1}
    assert len(c.get("/api/roster/mine", headers=e1, params={"start": "2026-11-01", "end": "2026-11-30"}).json()) == 2
    asyncio.run(_db(company).attendance.insert_one({"id": "a1", "company_id": cid, "user_id": company["emp1_id"], "date": "2026-11-02",
                                                    "mode": "office", "check_in_at": "2026-11-02T09:30:00+00:00", "minutes": 500}))
    grid = c.get("/api/roster", headers=hr, params={"start": "2026-11-01", "end": "2026-11-08"}).json()
    att = {x["date"]: x["attendance"] for x in grid["roster"]}
    assert att == {"2026-11-02": {"state": "late", "minutes": 30}, "2026-11-07": {"state": "missed"}}
    assert next(p for p in grid["people"] if p["id"] == company["emp1_id"])["flags"]["2026-11-04"] == "leave"
    # same-day swap: emp1 day <-> emp2 night, accepted by emp2, approved by HR
    mon = _future_monday().isoformat()
    c.post("/api/roster/assign", headers=hr, json={"user_ids": [company["emp1_id"]], "dates": [mon], "shift_id": day["id"]})
    c.post("/api/roster/assign", headers=hr, json={"user_ids": [company["emp2_id"]], "dates": [mon], "shift_id": night["id"]})
    c.post("/api/roster/publish", headers=hr, json={"start": mon, "end": mon})
    mine = c.get("/api/roster/mine", headers=e1, params={"start": mon, "end": mon}).json()[0]
    theirs = c.get("/api/roster/mine", headers=e2, params={"start": mon, "end": mon}).json()[0]
    sw = c.post("/api/roster/swaps", headers=e1, json={"roster_id": mine["id"], "with_user_id": company["emp2_id"],
                                                       "their_roster_id": theirs["id"]}).json()
    assert c.post(f"/api/roster/swaps/{sw['id']}", headers=e1, json={"action": "accept"}).status_code == 403
    assert c.post(f"/api/roster/swaps/{sw['id']}", headers=hr, json={"action": "approve"}).status_code == 409  # not accepted yet
    assert c.post(f"/api/roster/swaps/{sw['id']}", headers=e2, json={"action": "accept"}).json()["status"] == "accepted"
    assert c.post(f"/api/roster/swaps/{sw['id']}", headers=sup1, json={"action": "approve"}).status_code == 403  # not emp2's manager
    assert c.post(f"/api/roster/swaps/{sw['id']}", headers=hr, json={"action": "approve"}).json()["status"] == "approved"
    assert c.get("/api/roster/mine", headers=e1, params={"start": mon, "end": mon}).json()[0]["shift"]["name"] == "Night"
    assert c.get("/api/roster/mine", headers=e2, params={"start": mon, "end": mon}).json()[0]["shift"]["name"] == "Day"


# ---------------------------------------------------------------- 4.4 payroll
def test_payroll_month_finalise_and_exports(company):
    c, hr, adm = company["c"], H(company["hr"]), H(company["admin"])
    assert c.get("/api/payroll/2026-11", headers=hr).status_code == 402
    _set(company, plan="business")
    db, cid = _db(company), asyncio.run(_company_id(company))
    asyncio.run(db.users.update_many({}, {"$set": {"created_at": "2026-01-01T00:00:00+00:00"}}))
    c.post("/api/leave-types/import", headers=hr, json={"csv": "leave_type,days_per_year,carry_forward_max,needs_approval,paid\n"
                                                              "Casual leave,12,0,yes,yes\nUnpaid leave,0,0,yes,no\n"})
    e1 = company["emp1_id"]

    async def seed():
        await db.holidays.insert_one({"id": "h1", "company_id": cid, "date": "2026-11-06", "name": "Festival", "applies_to": "all"})
        for lid, d, t in (("l1", "2026-11-04", "Casual leave"), ("l2", "2026-11-05", "Unpaid leave")):
            await db.leaves.insert_one({"id": lid, "company_id": cid, "user_id": e1, "start_date": d, "end_date": d, "status": "approved",
                                        "leave_type": t, "days": 1})
        for d, m in (("2026-11-02", 600), ("2026-11-03", 480)):
            await db.attendance.insert_one({"id": d, "company_id": cid, "user_id": e1, "date": d, "mode": "office",
                                            "check_in_at": f"{d}T09:00:00+00:00", "minutes": m})
    asyncio.run(seed())
    data = c.get("/api/payroll/2026-11", headers=hr).json()
    row = next(r for r in data["rows"] if r["user_id"] == e1)
    assert (row["calendar_days"], row["weekly_off_days"], row["holidays"], row["working_days"]) == (30, 9, 1, 20)
    assert (row["present_days"], row["paid_leave_days"], row["unpaid_leave_days"], row["absent_days"]) == (2, 1, 1, 16)
    assert (row["lop_days"], row["paid_days"], row["overtime_hours"]) == (17, 13, 2.0)
    assert row["leave_by_type"] == {"Casual leave": 1, "Unpaid leave (unpaid)": 1} and row["attendance_source"] == "check-in"
    # someone who joined on 16 Nov is paid from then; someone joining in December isn't in November at all
    asyncio.run(db.users.update_one({"id": company["emp2_id"]}, {"$set": {"created_at": "2026-11-16T08:00:00+00:00"}}))
    asyncio.run(db.users.update_one({"id": company["dev_id"]}, {"$set": {"created_at": "2026-12-01T08:00:00+00:00"}}))
    rows = {r["user_id"]: r for r in c.get("/api/payroll/2026-11", headers=hr).json()["rows"]}
    assert company["dev_id"] not in rows
    late = rows[company["emp2_id"]]
    assert (late["not_yet_joined_days"], late["absent_days"], late["lop_days"], late["paid_days"]) == (9, 11, 11, 4)  # 9 working days before 16 Nov (6th is a holiday), 11 after; 15 days employed
    assert c.get("/api/payroll/2026-11", headers=H(company["emp1"])).status_code == 403
    # vendor formats need employee codes
    assert c.get("/api/payroll/2026-11/export", headers=hr, params={"fmt": "keka"}).status_code == 400
    users = c.get("/api/users", headers=adm).json()
    r = c.put("/api/payroll/codes", headers=hr, json={"codes": {u["id"]: f"E{i:03}" for i, u in enumerate(users)}}).json()
    assert r["errors"] == []
    assert c.put("/api/payroll/codes", headers=hr, json={"codes": {users[0]["id"]: "E001"}}).json()["errors"]  # duplicate
    keka = c.get("/api/payroll/2026-11/export", headers=hr, params={"fmt": "keka"})
    assert keka.headers["content-disposition"].endswith('_DRAFT.csv"')
    assert "Employee Number,Employee Name,Total Days,Present Days,Paid Leave,LOP Days,Overtime Hours" in keka.text
    # finalise freezes the numbers; later changes are reported, not applied
    assert c.post("/api/payroll/2026-11/finalise", headers=hr).json()["ok"]
    assert c.post("/api/payroll/2026-11/finalise", headers=hr).status_code == 409
    asyncio.run(db.attendance.insert_one({"id": "x", "company_id": cid, "user_id": e1, "date": "2026-11-09", "mode": "office",
                                          "check_in_at": "2026-11-09T09:00:00+00:00", "minutes": 480}))
    after = c.get("/api/payroll/2026-11", headers=hr).json()
    assert after["final"] and next(r for r in after["rows"] if r["user_id"] == e1)["present_days"] == 2
    assert "emp1" in after["changed_since_final"]
    tally = c.get("/api/payroll/2026-11/export", headers=hr, params={"fmt": "tally"})
    assert tally.status_code == 200 and '<VOUCHER VCHTYPE="Attendance" ACTION="Create">' in tally.text and "<DATE>20261130</DATE>" in tally.text
    assert "_DRAFT" not in tally.headers["content-disposition"]
    assert c.post("/api/payroll/2026-11/reopen", headers=hr).status_code == 403
    assert c.post("/api/payroll/2026-11/reopen", headers=adm).json()["ok"]
    assert c.get("/api/payroll/2026-12/finalise", headers=hr).status_code == 405


# ---------------------------------------------------------------- 4.6 goals and reviews
def test_goals_and_review_cycle(company):
    c, hr, sup1, e1 = company["c"], H(company["hr"]), H(company["sup1"]), H(company["emp1"])
    _set(company, plan="business")
    g = c.post("/api/goals", headers=sup1, json={"title": "Close 20 deals", "user_id": company["emp1_id"],
                                                 "metric": {"unit": "deals", "start": 0, "target": 20}, "weight": 50}).json()
    assert c.post("/api/goals", headers=H(company["sup2"]), json={"title": "Nope", "user_id": company["emp1_id"]}).status_code == 403
    assert c.post(f"/api/goals/{g['id']}/check-in", headers=e1, json={"current": 5, "note": "Q1"}).json()["progress"] == 25
    assert c.get("/api/goals", headers=H(company["emp2"]), params={"user_id": company["emp1_id"]}).status_code == 403
    cyc = c.post("/api/review-cycles", headers=hr, json={
        "name": "H2 2026", "period_start": "2026-07-01", "period_end": "2026-12-31", "self_due": "2027-01-10", "manager_due": "2027-01-20",
        "questions": [{"key": "wins", "label": "Biggest wins"}, {"key": "grow", "label": "Where to grow"}]}).json()
    assert c.post(f"/api/review-cycles/{cyc['id']}/launch", headers=hr).json()["reviews"] == 6  # everyone but the Super Admin
    mine = next(r for r in c.get("/api/reviews", headers=e1).json() if r["user_id"] == company["emp1_id"])
    assert mine["reviewer_id"] == company["sup1_id"]
    assert c.post(f"/api/reviews/{mine['id']}/manager", headers=sup1, json={"answers": {"wins": "x"}, "rating": 3}).status_code == 409
    assert c.post(f"/api/reviews/{mine['id']}/self", headers=e1, json={"answers": {"wins": "Shipped payroll"}}).json()["ok"]
    assert c.post(f"/api/reviews/{mine['id']}/manager", headers=sup1, json={"answers": {"wins": "Great"}, "rating": 9}).status_code == 400
    assert c.post(f"/api/reviews/{mine['id']}/manager", headers=e1, json={"answers": {"wins": "Me"}, "rating": 5}).status_code == 403
    assert c.post(f"/api/reviews/{mine['id']}/manager", headers=sup1, json={"answers": {"wins": "Great quarter"}, "rating": 4}).json()["ok"]
    ev = c.get(f"/api/reviews/{mine['id']}/evidence", headers=sup1).json()
    assert ev["goals"][0]["progress"] == 25
    assert c.post(f"/api/reviews/{mine['id']}/draft", headers=sup1).status_code == 503  # no AI key in tests: write it yourself
    seen = next(r for r in c.get("/api/reviews", headers=e1).json() if r["id"] == mine["id"])
    assert seen["manager"] is None  # not before release
    assert c.post(f"/api/reviews/{mine['id']}/acknowledge", headers=e1, json={}).status_code == 409
    assert c.post(f"/api/review-cycles/{cyc['id']}/release", headers=hr).json()["released"] == 1
    seen = next(r for r in c.get("/api/reviews", headers=e1).json() if r["id"] == mine["id"])
    assert seen["manager"]["rating"] == 4
    assert c.post(f"/api/reviews/{mine['id']}/acknowledge", headers=e1, json={"comment": "Thanks"}).json()["ok"]
    assert c.get("/api/reviews", headers=H(company["emp2"])).json()[0]["user_id"] == company["emp2_id"]  # only their own


# ---------------------------------------------------------------- 4.2 white-label partners
def test_partner_creates_branded_clients(company, monkeypatch):
    c, adm = company["c"], H(company["admin"])
    body = {"company_name": "Client One", "admin_name": "Cleo", "admin_email": "cleo@client.example", "plan": "business"}
    assert c.post("/api/partner/clients", headers=adm, json=body).status_code == 403  # not a partner yet
    _set(company, partner={"enabled": True, "max_clients": 1})
    c.put("/api/branding", headers=adm, json={"app_name": "PeopleFirst", "primary_color": "#0E7490"})
    assert c.post("/api/partner/clients", headers=H(company["emp1"]), json=body).status_code == 403
    made = c.post("/api/partner/clients", headers=adm, json=body).json()
    assert c.post("/api/partner/clients", headers=adm, json={**body, "admin_email": "x@y.example"}).status_code == 402  # limit
    login = c.post("/api/auth/login", json={"email": "cleo@client.example", "password": made["temporary_password"]}).json()
    assert login["user"]["must_change_password"] is True
    ws = c.get("/api/workspace", headers=H(login["token"])).json()
    assert ws["brand"]["name"] == "PeopleFirst" and ws["brand"]["primary_color"] == "#0E7490"  # the partner's product
    ov = c.get("/api/partner", headers=adm).json()
    assert ov["clients"][0]["name"] == "Client One" and ov["clients"][0]["active_people"] == 1
    assert "Client One,business,1" in c.get("/api/partner/usage.csv", headers=adm).text
    # the client's people are not visible to the partner
    assert all(u["email"] != "cleo@client.example" for u in c.get("/api/users", headers=adm).json())
    r = c.post("/api/auth/change-password", headers=H(login["token"]), json={"current_password": made["temporary_password"],
                                                                             "new_password": "a-better-password-9"})
    assert r.status_code == 200
    assert c.get("/api/auth/me", headers=H(r.json()["token"])).json()["must_change_password"] is False


# ---------------------------------------------------------------- 4.7 deletion requests, 4.3 single-company servers
def test_account_deletion_request_tells_hr(company):
    c, e1 = company["c"], H(company["emp1"])
    r = c.post("/api/account/deletion-request", headers=e1, json={"reason": "Leaving"}).json()
    assert r["ok"] and r["told"] == 2  # HR and the Super Admin
    assert c.post("/api/account/deletion-request", headers=e1, json={}).status_code == 409
    assert c.get("/api/account/deletion-requests", headers=e1).status_code == 403
    rows = c.get("/api/account/deletion-requests", headers=H(company["hr"])).json()
    assert rows[0]["user_name"] == "emp1" and rows[0]["status"] == "open"
    notes = c.get("/api/notifications", headers=H(company["hr"])).json()
    items = notes if isinstance(notes, list) else notes.get("items", [])
    assert any(n.get("type") == "deletion_request" or "deleted" in str(n) for n in items)


def test_single_company_server_closes_sign_up(company, monkeypatch):
    monkeypatch.setenv("SINGLE_COMPANY", "true")
    r = company["c"].post("/api/auth/register-company", json={"company_name": "Other", "admin_name": "O", "admin_email": "o@other.example",
                                                               "admin_password": "password-123"})
    assert r.status_code == 403
