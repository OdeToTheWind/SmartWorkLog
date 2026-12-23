"""Roadmap 3.1: per-person analytics — own data, managers for their people, no rankings."""
from datetime import date

from conftest import H


def test_person_analytics_and_access(company):
    c, e1 = company["c"], H(company["emp1"])
    adm = H(company["admin"])
    p = c.post("/api/projects", headers=adm, json={"name": "Website"}).json()
    c.post("/api/time/entries", headers=e1, json={"date": date.today().isoformat(), "minutes": 120, "project_id": p["id"]})
    c.post("/api/time/entries", headers=e1, json={"date": date.today().isoformat(), "minutes": 60})
    c.post("/api/daily-updates", headers=e1, json={"raw_message": "Stuck on the API keys", "blocker_text": "No API keys", "mood_score": 2})
    c.post("/api/attendance/check-in", headers=e1, json={"mode": "remote"})
    r = c.get("/api/analytics/person", headers=e1, params={"weeks": 4}).json()
    assert len(r["weeks"]) == 4 and r["weeks"][-1]["hours"] == 3.0 and r["weeks"][-1]["blockers"] == 1
    assert r["weeks"][-1]["mood"] == 2 and r["weeks"][-1]["updates"] == 1
    assert r["focus"]["projects"][0] == {"name": "Website", "hours": 2.0, "pct": 67}
    assert r["expected_weekly_hours"] == 40
    assert "No daily updates in recent weeks." not in r["observations"]  # this week's update counts
    assert "No daily updates in recent weeks." in c.get("/api/analytics/person", headers=H(company["emp2"])).json()["observations"]
    # access: own supervisor yes (and audited), other supervisor / peers no
    assert c.get("/api/analytics/person", headers=H(company["sup1"]), params={"user_id": company["emp1_id"]}).status_code == 200
    assert c.get("/api/analytics/person", headers=H(company["sup2"]), params={"user_id": company["emp1_id"]}).status_code == 403
    assert c.get("/api/analytics/person", headers=H(company["emp2"]), params={"user_id": company["emp1_id"]}).status_code == 403
    audit = c.get("/api/audit-log", headers=adm).json()
    rows = audit if isinstance(audit, list) else audit.get("items", [])
    assert any(a["action_type"] == "analytics_viewed" for a in rows)
    names = [x["name"] for x in c.get("/api/analytics/people", headers=H(company["sup1"])).json()]
    assert names == sorted(names) and len(names) == 2  # their report + themselves
