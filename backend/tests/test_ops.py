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


def test_scheduled_job_runs_once_per_firing_across_processes(app_ctx):
    import asyncio
    from worklog import lifecycle
    runs = []

    async def job():
        runs.append(1)

    async def fire_twice():
        a = lifecycle._locked(job, "test_job")
        b = lifecycle._locked(job, "test_job")   # e.g. a second server or a worker
        await asyncio.gather(a(), b())
    asyncio.run(fire_twice())
    assert runs == [1]
    ids = [j[2] for j in lifecycle.all_jobs()]
    assert {"daily_digest", "weekly_pdf", "autopilot_hourly", "retention_daily", "demo_cleanup"} <= set(ids)
