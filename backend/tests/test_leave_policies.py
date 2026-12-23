"""Roadmap 2.5: leave types, balances, holidays per region, carry-forward."""
import asyncio
from datetime import date, timedelta
from pathlib import Path

from conftest import H

KIT = Path(__file__).resolve().parents[2] / "docs" / "setup-kit"


def _next_monday():
    """A Monday in March next year: in the future, and the whole week falls inside one year."""
    d = date(date.today().year + 1, 3, 1)
    return d + timedelta(days=(7 - d.weekday()) % 7)


def test_without_leave_types_leave_works_as_before(company):
    c = company["c"]
    mon = _next_monday()
    r = c.post("/api/leaves", headers=H(company["emp1"]), json={"start_date": mon.isoformat(),
                                                                 "end_date": (mon + timedelta(days=6)).isoformat(),
                                                                 "leave_type": "anything"})
    assert r.status_code == 200 and r.json()["days"] == 5  # Sat/Sun are weekly off by default


def test_leave_types_balances_holidays_and_carry(company):
    c, adm, e1, e2 = company["c"], H(company["admin"]), H(company["emp1"]), H(company["emp2"])
    r = c.post("/api/leave-types/import", headers=adm, json={"csv": (KIT / "leave-types.csv").read_text()}).json()
    assert r == {"saved": 4, "errors": []}
    assert c.post("/api/leave-types/import", headers=e1, json={"csv": "x"}).status_code == 403
    names = [t["name"] for t in c.get("/api/leave-types", headers=e1).json()]
    assert names == ["Casual leave", "Earned leave", "Sick leave", "Unpaid leave"]
    mon = _next_monday()
    y = mon.year
    # a regional holiday on Tuesday only for the Karnataka office
    tue = mon + timedelta(days=1)
    csv_text = f"date,name,applies_to\n{tue.isoformat()},Ugadi,KA\n{mon.year}-13-40,Bad,all\n"
    imp = c.post("/api/holidays/import", headers=adm, json={"csv": csv_text}).json()
    assert imp["saved"] == 1 and imp["errors"][0]["row"] == 3
    c.patch(f"/api/policies/user/{company['emp1_id']}", headers=adm, json={"holiday_region": "KA"})
    assert [h["name"] for h in c.get("/api/holidays", headers=e1, params={"year": tue.year}).json()] == ["Ugadi"]
    assert c.get("/api/holidays", headers=e2, params={"year": tue.year}).json() == []
    week = {"start_date": mon.isoformat(), "end_date": (mon + timedelta(days=4)).isoformat()}
    # unknown type → told the choices
    bad = c.post("/api/leaves", headers=e1, json={**week, "leave_type": "annual"})
    assert bad.status_code == 400 and "Casual leave" in bad.json()["detail"]
    a = c.post("/api/leaves", headers=e1, json={**week, "leave_type": "casual leave"}).json()
    b = c.post("/api/leaves", headers=e2, json={**week, "leave_type": "Casual leave"}).json()
    assert a["days"] == 4 and b["days"] == 5 and a["leave_type_code"] == "casual_leave"  # holiday not counted for KA
    bal = {t["code"]: t for t in c.get("/api/leave/balances", headers=e1, params={"year": y}).json()["types"]}
    assert bal["casual_leave"]["pending"] == 4 and bal["casual_leave"]["available"] == 8
    # over the balance → refused; unpaid leave is unlimited and needs approval
    nxt = mon + timedelta(days=7)
    over = c.post("/api/leaves", headers=e1, json={"start_date": nxt.isoformat(),
                                                    "end_date": (nxt + timedelta(days=13)).isoformat(),
                                                    "leave_type": "Casual leave"})
    assert over.status_code == 400 and "8 available" in over.json()["detail"]
    assert c.post("/api/leaves", headers=e1, json={"start_date": nxt.isoformat(), "end_date": (nxt + timedelta(days=13)).isoformat(),
                                                    "leave_type": "Unpaid leave"}).status_code == 200
    c.post(f"/api/leaves/{a['id']}/approve", headers=H(company["sup1"]), json={"approved": True})
    bal = {t["code"]: t for t in c.get("/api/leave/balances", headers=e1, params={"year": y}).json()["types"]}
    assert bal["casual_leave"]["used"] == 4 and bal["casual_leave"]["pending"] == 0
    # balances are private: other employees can't look, the supervisor can
    assert c.get("/api/leave/balances", headers=e2, params={"user_id": company["emp1_id"]}).status_code == 403
    assert c.get("/api/leave/balances", headers=H(company["sup1"]), params={"user_id": company["emp1_id"]}).status_code == 200
    # adjustments and carry-forward (sick leave: 10/year, carry up to 5)
    assert c.post("/api/leave/adjustments", headers=adm, json={"user_id": company["emp2_id"], "leave_type": "Sick leave",
                                                               "days": -7, "reason": "used before go-live", "year": y - 1}).status_code == 200
    res = c.post("/api/leave/carry-forward", headers=adm, json={"year": y}).json()
    again = c.post("/api/leave/carry-forward", headers=adm, json={"year": y}).json()
    assert res["records"] > 0 and again["records"] == 0  # idempotent
    s2 = {t["code"]: t for t in c.get("/api/leave/balances", headers=e2, params={"year": y}).json()["types"]}
    s1 = {t["code"]: t for t in c.get("/api/leave/balances", headers=e1, params={"year": y}).json()["types"]}
    assert s2["sick_leave"]["carried"] == 3 and s1["sick_leave"]["carried"] == 5
    assert s1["earned_leave"]["carried"] == 15 and "casual_leave" not in {k for k, v in s1.items() if v["carried"]}


def test_type_without_approval_is_approved_at_once(company):
    c, adm = company["c"], H(company["admin"])
    c.post("/api/leave-types", headers=adm, json={"name": "Work from home day", "days_per_year": 24, "needs_approval": False})
    mon = _next_monday()
    r = c.post("/api/leaves", headers=H(company["emp1"]), json={"start_date": mon.isoformat(), "end_date": mon.isoformat(),
                                                                 "leave_type": "Work from home day"}).json()
    assert r["status"] == "approved"
    server = company["server"]
    notes = asyncio.run(server.db.notifications.count_documents({"type": "leave_requested"}))
    assert notes == 0
