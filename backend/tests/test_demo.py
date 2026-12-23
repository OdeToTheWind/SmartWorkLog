"""Public demo workspace and operator commands."""
import asyncio
import sys
from datetime import datetime, timedelta, timezone

from conftest import H


def test_demo_start_seeds_a_usable_workspace_and_cleanup(app_ctx):
    server, c = app_ctx
    seed = sys.modules["seed"]
    seed._DEMO_STARTS.clear()
    r = c.post("/api/demo/start")
    assert r.status_code == 200, r.text
    tok, cid = r.json()["token"], r.json()["user"]["company_id"]
    tasks = c.get("/api/tasks", headers=H(tok)).json()
    assert len(tasks) >= 8 and any(t["status"] == "blocked" for t in tasks)
    assert len(c.get("/api/users", headers=H(tok)).json()) == 8
    assert c.get("/api/time/entries", headers=H(tok), params={"scope": "company"}).status_code == 200
    # demo workspaces are separate tenants and expire
    for _ in range(4):
        assert c.post("/api/demo/start").status_code == 200
    assert c.post("/api/demo/start").status_code == 429

    async def expire_and_clean():
        await server.db.companies.update_one({"id": cid}, {"$set": {"expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}})
        await seed.cleanup_demos()
        return await server.db.companies.find_one({"id": cid}), await server.db.tasks.count_documents({"company_id": cid})
    company, n = asyncio.run(expire_and_clean())
    assert company is None and n == 0
    assert c.get("/api/tasks", headers=H(tok)).status_code == 401


def test_manage_set_plan_override(app_ctx, capsys, monkeypatch):
    server, c = app_ctx
    import manage
    monkeypatch.setattr(manage, "core", server)
    r = c.post("/api/auth/register-company", json={"company_name": "Big", "admin_name": "B",
                                                   "admin_email": "big@example.com", "admin_password": "password-123"})
    cid = r.json()["user"]["company_id"]
    asyncio.run(manage.main(["set-plan", cid, "enterprise", "--until", "2099-01-01", "--seats", "400"]))
    ws = c.get("/api/workspace", headers=H(r.json()["token"])).json()
    assert ws["company"]["plan"] == "enterprise"
    asyncio.run(manage.main(["list-companies"]))
    assert "enterprise" in capsys.readouterr().out
