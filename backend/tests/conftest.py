"""In-process test harness: runs the FastAPI app against an in-memory MongoDB (mongomock-motor).
No running server, real database or external API is needed:  pip install mongomock-motor && pytest backend/tests
"""
import os, sys, uuid
from pathlib import Path

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "worklog_test")
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)
os.environ.setdefault("MAKE_WEBHOOK_SECRET", "test-make-secret")
os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test-tg-secret"
os.environ["GEMINI_API_KEY"] = ""
os.environ["EMERGENT_LLM_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture()
def app_ctx():
    mongomock_motor = pytest.importorskip("mongomock_motor")
    from fastapi.testclient import TestClient
    import server

    server.db = mongomock_motor.AsyncMongoMockClient()[f"t{uuid.uuid4().hex[:8]}"]
    server._LOGIN_FAILS.clear()
    return server, TestClient(server.app)  # not used as a context manager → startup hooks are skipped


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture()
def company(app_ctx):
    """One company with: admin, hr, two supervisors, two employees (one per supervisor), a developer."""
    server, c = app_ctx
    r = c.post("/api/auth/register-company", json={"company_name": "Acme", "admin_name": "Admin",
                                                    "admin_email": "Admin@Acme.com", "admin_password": "password-123"})
    assert r.status_code == 200, r.text
    admin = r.json()
    out = {"c": c, "server": server, "admin": admin["token"], "admin_id": admin["user"]["id"]}

    def mk(name, role, **extra):
        rr = c.post("/api/users", headers=H(out["admin"]), json={"name": name, "email": f"{name}@acme.com",
                                                                 "password": "password-123", "role": role, **extra})
        assert rr.status_code == 200, rr.text
        uid = rr.json()["id"]
        tok = c.post("/api/auth/login", json={"email": f"{name}@acme.com", "password": "password-123"}).json()["token"]
        out[name] = tok
        out[name + "_id"] = uid
        return uid

    team = c.post("/api/teams", headers=H(out["admin"]), json={"name": "Eng"}).json()["id"]
    out["team_id"] = team
    mk("hr", "hr")
    s1 = mk("sup1", "supervisor")
    s2 = mk("sup2", "supervisor")
    mk("emp1", "employee", supervisor_id=s1, team_id=team)
    mk("emp2", "employee", supervisor_id=s2, team_id=team)
    mk("dev", "developer", team_id=team)
    return out
