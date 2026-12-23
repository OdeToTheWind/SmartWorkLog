"""Operational endpoints used by hosting and uptime monitors."""


def test_health_ok(app_ctx):
    server, c = app_ctx
    r = c.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["checks"]["database"] == "ok"
    assert "version" in body and body["checks"]["ai"] == "rules"


def test_health_reports_database_down(app_ctx, monkeypatch):
    server, c = app_ctx

    async def boom(*a, **k):
        raise RuntimeError("no server")
    monkeypatch.setattr(server.db, "command", boom)
    r = c.get("/api/health")
    assert r.status_code == 503 and r.json()["checks"]["database"] == "down"
