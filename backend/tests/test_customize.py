"""Roadmap 3.5 (custom fields, report templates) and 3.6 (branding add-on)."""
import asyncio
import base64
import struct
import zlib

from conftest import H


def _plan(company, plan, addons=None):
    s = company["server"]
    upd = {"plan": plan, **({"addons": addons} if addons is not None else {})}
    asyncio.run(s.db.companies.update_one({}, {"$set": upd}))


def _png():
    raw = b"\x00\xff\x00\x00"
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_custom_fields_values_and_export(company):
    c, adm, e1 = company["c"], H(company["admin"]), H(company["emp1"])
    body = {"entity": "task", "key": "cost_centre", "label": "Cost centre", "type": "select", "options": ["Ops", "R&D"]}
    assert c.post("/api/custom-fields", headers=adm, json=body).status_code == 402  # team plan
    _plan(company, "business")
    assert c.post("/api/custom-fields", headers=e1, json=body).status_code == 403
    assert c.post("/api/custom-fields", headers=adm, json={**body, "options": ["only one"]}).status_code == 400
    assert c.post("/api/custom-fields", headers=adm, json=body).status_code == 200
    c.post("/api/custom-fields", headers=adm, json={"entity": "task", "key": "units", "label": "Units", "type": "number"})
    assert c.post("/api/custom-fields", headers=adm, json={**body, "type": "text"}).status_code == 409  # type is fixed
    tid = c.post("/api/tasks", headers=adm, json={"title": "Ship it", "assigned_to_user_id": company["emp1_id"]}).json()["id"]
    assert c.put(f"/api/custom-values/task/{tid}", headers=e1, json={"values": {"cost_centre": "Sales"}}).status_code == 400
    assert c.put(f"/api/custom-values/task/{tid}", headers=e1, json={"values": {"nope": 1}}).status_code == 400
    r = c.put(f"/api/custom-values/task/{tid}", headers=e1, json={"values": {"cost_centre": "R&D", "units": "3"}})
    assert r.json()["custom"] == {"cost_centre": "R&D", "units": 3.0}
    assert c.put(f"/api/custom-values/task/{tid}", headers=H(company["emp2"]), json={"values": {"units": 1}}).status_code == 404
    # export template with a custom column
    cols = c.get("/api/export-templates/columns", headers=adm, params={"entity": "tasks"}).json()
    assert {"column": "custom.cost_centre", "label": "Cost centre"} in cols["custom"]
    t = c.post("/api/export-templates", headers=adm, json={"name": "Tasks by cost centre", "entity": "tasks",
                                                           "columns": ["title", "assignee", "custom.cost_centre"]}).json()
    assert c.post("/api/export-templates", headers=adm, json={"name": "x", "entity": "tasks", "columns": ["password_hash"]}).status_code == 400
    csv_text = c.get(f"/api/export-templates/{t['id']}.csv", headers=adm).text.splitlines()
    assert csv_text[0] == "title,assignee,custom.cost_centre" and "Ship it,emp1,R&D" in csv_text


def test_daily_update_templates_per_team(company):
    c, adm = company["c"], H(company["admin"])
    _plan(company, "business")
    q = [{"key": "done", "label": "What did you finish?", "required": True}, {"key": "next", "label": "What's next?"}]
    assert c.post("/api/report-templates/daily-update", headers=adm, json={"name": "Default", "questions": q}).status_code == 200
    assert c.post("/api/report-templates/daily-update", headers=adm, json={"name": "Other default", "questions": q}).status_code == 409
    c.post("/api/report-templates/daily-update", headers=adm, json={"name": "Engineering", "team_ids": [company["team_id"]],
                                                                     "questions": [{"key": "shipped", "label": "Shipped?"}]})
    assert c.get("/api/report-templates/mine", headers=H(company["emp1"])).json()["template"]["name"] == "Engineering"
    assert c.get("/api/report-templates/mine", headers=H(company["sup1"])).json()["template"]["name"] == "Default"


def test_branding_addon_logo_and_public_lookup(company, monkeypatch):
    c, adm = company["c"], H(company["admin"])
    monkeypatch.setenv("BRAND_ROOT_DOMAIN", "worklog.example")
    assert c.put("/api/branding", headers=adm, json={"app_name": "AcmeWork"}).status_code == 402
    _plan(company, "team", addons=["branding"])
    assert c.put("/api/branding", headers=H(company["hr"]), json={"app_name": "X"}).status_code == 403
    assert c.put("/api/branding", headers=adm, json={"primary_color": "red"}).status_code == 400
    assert c.put("/api/branding", headers=adm, json={"subdomain": "api"}).status_code == 400
    r = c.put("/api/branding", headers=adm, json={"app_name": "AcmeWork", "primary_color": "#E11D48", "subdomain": "acme"}).json()
    assert r["enabled"] and r["brand"]["name"] == "AcmeWork"
    svg = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>").decode()
    assert c.put("/api/branding/logo", headers=adm, json={"data_base64": svg}).status_code == 400
    assert c.put("/api/branding/logo", headers=adm, json={"data_base64": "data:image/png;base64," + base64.b64encode(_png()).decode()}).json()["version"] == 1
    pub = c.get("/api/public/branding", params={"host": "acme.worklog.example"}).json()
    assert pub["branded"] and pub["name"] == "AcmeWork" and pub["primary_color"] == "#E11D48" and pub["logo_url"].endswith("v=1")
    img = c.get(pub["logo_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/public/branding", params={"host": "other.worklog.example"}).json() == {"branded": False}
    # solo can't buy the add-on; dropping it hides branding everywhere
    _plan(company, "team", addons=[])
    assert c.get("/api/public/branding", params={"host": "acme.worklog.example"}).json() == {"branded": False}
    # weekly PDF still renders with colour + logo
    from worklog import reports
    pdf = reports._render_weekly_pdf("AcmeWork", [], 0, "All good", "#E11D48", _png())
    assert pdf[:4] == b"%PDF"


def test_cors_preflight_allows_every_method_the_api_uses(company):
    """The app and API often sit on different origins; PUT screens (branding, SSO, calendar) must pass preflight."""
    for method in ("PUT", "PATCH", "DELETE"):
        r = company["c"].options("/api/branding", headers={"Origin": "https://app.example", "Access-Control-Request-Method": method,
                                                           "Access-Control-Request-Headers": "authorization,content-type"})
        assert r.status_code == 200 and method in r.headers["access-control-allow-methods"], method
