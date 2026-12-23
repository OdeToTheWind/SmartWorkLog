"""Regression tests for the security / correctness fixes (run in-process, see conftest.py)."""
from conftest import H


def task(c, tok, assignee, **kw):
    r = c.post("/api/tasks", headers=H(tok), json={"title": kw.pop("title", "T"), "assigned_to_user_id": assignee, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------- auth ----------
def test_weak_and_leaked_jwt_secret_rejected():
    import importlib, os, sys, pytest
    old = os.environ["JWT_SECRET"]
    os.environ["JWT_SECRET"] = "smart-worklog-ai-secret-change-in-prod-9f8a7b6c5d4e3f2a1"
    [sys.modules.pop(m, None) for m in list(sys.modules) if m in ("server", "advanced", "projects", "leave_policies", "whatsapp", "analytics", "calendar_import", "sso", "customize", "perks", "shifts", "payroll", "reviews", "partners", "account", "billing", "seed") or m.startswith("worklog")]
    try:
        with pytest.raises(RuntimeError):
            importlib.import_module("server")
    finally:
        os.environ["JWT_SECRET"] = old
        [sys.modules.pop(m, None) for m in list(sys.modules) if m in ("server", "advanced", "projects", "leave_policies", "whatsapp", "analytics", "calendar_import", "sso", "customize", "perks", "shifts", "payroll", "reviews", "partners", "account", "billing", "seed") or m.startswith("worklog")]


def test_login_is_case_insensitive_and_password_min(company):
    c = company["c"]
    assert c.post("/api/auth/login", json={"email": "ADMIN@acme.com", "password": "password-123"}).status_code == 200
    r = c.post("/api/users", headers=H(company["admin"]), json={"name": "x", "email": "x@acme.com", "password": "short", "role": "employee"})
    assert r.status_code == 400
    # duplicate with different case
    r = c.post("/api/users", headers=H(company["admin"]), json={"name": "x", "email": "EMP1@ACME.COM", "password": "password-123", "role": "employee"})
    assert r.status_code == 400


def test_login_rate_limited(company):
    c = company["c"]
    for _ in range(10):
        assert c.post("/api/auth/login", json={"email": "hr@acme.com", "password": "wrong-password"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "hr@acme.com", "password": "password-123"}).status_code == 429


def test_deactivated_user_token_stops_working(company):
    c = company["c"]
    assert c.get("/api/auth/me", headers=H(company["emp1"])).status_code == 200
    assert c.patch(f"/api/users/{company['emp1_id']}", headers=H(company["hr"]), json={"active": False}).status_code == 200
    assert c.get("/api/auth/me", headers=H(company["emp1"])).status_code == 401


def test_role_change_applies_immediately(company):
    c = company["c"]
    c.patch(f"/api/users/{company['sup1_id']}", headers=H(company["hr"]), json={"role": "employee"})
    assert c.get("/api/leaves", headers=H(company["sup1"])).status_code == 200
    assert c.get("/api/tasks-archived", headers=H(company["sup1"])).status_code == 403


def test_password_change_revokes_other_sessions(company):
    c = company["c"]
    old = company["emp1"]
    r = c.post("/api/auth/change-password", headers=H(old), json={"current_password": "password-123", "new_password": "new-password-456"})
    assert r.status_code == 200 and r.json()["token"]
    assert c.get("/api/auth/me", headers=H(old)).status_code == 401
    assert c.get("/api/auth/me", headers=H(r.json()["token"])).status_code == 200


# ---------- privilege escalation ----------
def test_hr_cannot_grant_super_admin(company):
    c = company["c"]
    r = c.patch(f"/api/users/{company['emp1_id']}", headers=H(company["hr"]), json={"role": "super_admin"})
    assert r.status_code == 403
    r = c.patch(f"/api/users/{company['hr_id']}", headers=H(company["hr"]), json={"role": "super_admin"})
    assert r.status_code == 403


def test_cross_company_team_and_supervisor_refs_rejected(company):
    c = company["c"]
    other = c.post("/api/auth/register-company", json={"company_name": "Other", "admin_name": "O",
                                                       "admin_email": "o@other.com", "admin_password": "password-123"}).json()
    r = c.patch(f"/api/users/{company['emp1_id']}", headers=H(company["hr"]), json={"supervisor_id": other["user"]["id"]})
    assert r.status_code == 400


# ---------- task scoping ----------
def test_supervisor_cannot_touch_other_supervisors_tasks(company):
    c = company["c"]
    t2 = task(c, company["sup2"], company["emp2_id"])
    assert c.get(f"/api/tasks/{t2}", headers=H(company["sup1"])).status_code == 404
    assert c.patch(f"/api/tasks/{t2}", headers=H(company["sup1"]), json={"title": "hijack"}).status_code == 403
    r = c.post(f"/api/tasks/{t2}/priority", headers=H(company["sup1"]), json={"new_priority": "critical", "reason": "because I can, really"})
    assert r.status_code == 403
    assert c.post(f"/api/tasks/{t2}/archive", headers=H(company["sup1"]), json={"reason": "nope nope"}).status_code == 403
    # own report still works
    t1 = task(c, company["sup1"], company["emp1_id"])
    assert c.patch(f"/api/tasks/{t1}", headers=H(company["sup1"]), json={"status": "in_progress"}).status_code == 200


def test_invalid_status_rejected(company):
    c = company["c"]
    t1 = task(c, company["emp1"], company["emp1_id"])
    assert c.patch(f"/api/tasks/{t1}", headers=H(company["emp1"]), json={"status": "whatever"}).status_code == 400


def test_employee_cannot_sacrifice_others_tasks(company):
    c = company["c"]
    mine = task(c, company["emp1"], company["emp1_id"], priority="low")
    theirs = task(c, company["sup2"], company["emp2_id"], priority="critical")
    r = c.post(f"/api/tasks/{mine}/priority", headers=H(company["emp1"]),
               json={"new_priority": "medium", "reason": "need this done sooner", "requires_sacrifice": True, "sacrificed_task_ids": [theirs]})
    assert r.status_code == 400
    assert c.get(f"/api/tasks/{theirs}", headers=H(company["hr"])).json()["priority"] == "critical"


def test_daily_update_cannot_complete_others_tasks(company):
    c = company["c"]
    theirs = task(c, company["sup2"], company["emp2_id"])
    mine = task(c, company["emp1"], company["emp1_id"])
    r = c.post("/api/daily-updates", headers=H(company["emp1"]), json={"raw_message": "done stuff", "completed_task_ids": [theirs, mine]})
    assert r.status_code == 200
    assert c.get(f"/api/tasks/{theirs}", headers=H(company["hr"])).json()["status"] == "todo"
    assert c.get(f"/api/tasks/{mine}", headers=H(company["hr"])).json()["status"] == "done"


def test_streak_not_inflated_by_resubmitting(company):
    c = company["c"]
    for _ in range(3):
        r = c.post("/api/daily-updates", headers=H(company["emp1"]), json={"raw_message": "update"})
    assert r.json()["streak"] == 1


# ---------- leave / audit / dailies ----------
def test_leave_approval_scoped(company):
    c = company["c"]
    l2 = c.post("/api/leaves", headers=H(company["emp2"]), json={"start_date": "2030-01-01", "end_date": "2030-01-02"}).json()["id"]
    assert c.post(f"/api/leaves/{l2}/approve", headers=H(company["sup1"]), json={"approved": True}).status_code == 403
    own = c.post("/api/leaves", headers=H(company["sup1"]), json={"start_date": "2030-01-01", "end_date": "2030-01-01"}).json()["id"]
    assert c.post(f"/api/leaves/{own}/approve", headers=H(company["sup1"]), json={"approved": True}).status_code == 403
    assert c.post(f"/api/leaves/{l2}/approve", headers=H(company["sup2"]), json={"approved": True}).status_code == 200
    bad = c.post("/api/leaves", headers=H(company["emp1"]), json={"start_date": "2030-01-05", "end_date": "2030-01-01"})
    assert bad.status_code == 400


def test_supervisor_cannot_read_other_teams_daily_updates(company):
    c = company["c"]
    c.post("/api/daily-updates", headers=H(company["emp2"]), json={"raw_message": "private"})
    r = c.get("/api/daily-updates", headers=H(company["sup1"]), params={"user_id": company["emp2_id"]})
    assert r.status_code == 403


def test_developer_audit_log_is_scoped(company):
    c = company["c"]
    task(c, company["sup2"], company["emp2_id"], title="secret")
    rows = c.get("/api/audit-log", headers=H(company["dev"])).json()
    assert all(r.get("performed_by_user_id") == company["dev_id"] or r.get("target_user_id") == company["dev_id"] for r in rows)


# ---------- webhooks ----------
def test_telegram_webhook_requires_secret(company):
    c = company["c"]
    c.post("/api/telegram/link", headers=H(company["emp1"]), json={"telegram_chat_id": "12345"})
    upd = {"message": {"chat": {"id": 12345, "type": "private"}, "from": {"username": "x"}, "text": "/leave"}}
    assert c.post("/api/telegram/webhook", json=upd).status_code == 401
    assert c.post("/api/telegram/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 401
    assert c.post("/api/telegram/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "test-tg-secret"}).status_code == 200


def test_telegram_word_leave_does_not_file_leave(company):
    c = company["c"]
    c.post("/api/telegram/link", headers=H(company["emp1"]), json={"telegram_chat_id": "777"})
    upd = {"message": {"chat": {"id": 777, "type": "private"}, "from": {}, "text": "I will leave early today"}}
    c.post("/api/telegram/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "test-tg-secret"})
    assert c.get("/api/leaves", headers=H(company["emp1"])).json() == []


def test_telegram_chat_id_cannot_be_claimed_twice(company):
    c = company["c"]
    assert c.post("/api/telegram/link", headers=H(company["emp1"]), json={"telegram_chat_id": "555"}).status_code == 200
    assert c.post("/api/telegram/link", headers=H(company["emp2"]), json={"telegram_chat_id": "555"}).status_code == 400


def test_cron_requires_secret(company):
    c = company["c"]
    assert c.post("/api/cron/generate-digest", params={"company_id": "x"}).status_code == 401
    assert c.post("/api/cron/generate-digest", params={"company_id": "x", "secret": "nope"}).status_code == 401
    r = c.post("/api/cron/generate-digest", params={"company_id": "missing"}, headers={"X-Make-Secret": "test-make-secret"})
    assert r.status_code == 404


def test_files_require_valid_active_user(company):
    c = company["c"]
    assert c.get("/api/files/abc").status_code == 401
    assert c.get("/api/files/abc", params={"auth": "garbage"}).status_code == 401
