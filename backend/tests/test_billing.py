"""Billing: trials, read-only lock, signed webhooks (Razorpay + Stripe), seat caps, checkout guards."""
import asyncio
import hashlib
import hmac
import json
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from conftest import H

RZP_SECRET = "rzp-webhook-secret"
STRIPE_SECRET = "whsec_test"


@pytest.fixture()
def billing_on(monkeypatch):
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_key")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "rzp_test_secret")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", RZP_SECRET)
    monkeypatch.setenv("RAZORPAY_PLAN_TEAM_MONTHLY", "plan_team_m")
    monkeypatch.setenv("RAZORPAY_PLAN_BUSINESS_YEARLY", "plan_biz_y")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", STRIPE_SECRET)
    monkeypatch.setenv("STRIPE_PRICE_TEAM_MONTHLY", "price_team_m")


def _set(server, cid, **fields):
    async def go():
        await server.db.companies.update_one({"id": cid}, {"$set": fields})
        return await server.db.companies.find_one({"id": cid}, {"_id": 0})
    return asyncio.run(go())


def _cid(company):
    return company["c"].get("/api/auth/me", headers=H(company["admin"])).json()["company_id"]


def _rzp(c, event, sub, event_id="evt1", payment=None, secret=RZP_SECRET):
    body = json.dumps({"event": event, "payload": {"subscription": {"entity": sub},
                                                   **({"payment": {"entity": payment}} if payment else {})}}).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return c.post("/api/billing/webhook/razorpay", content=body,
                  headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id, "Content-Type": "application/json"})


def _stripe(c, evt, secret=STRIPE_SECRET, ts=None):
    body = json.dumps(evt).encode()
    ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return c.post("/api/billing/webhook/stripe", content=body,
                  headers={"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"})


def test_without_provider_nothing_is_enforced(company):
    c = company["c"]
    r = c.get("/api/billing", headers=H(company["admin"]))
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["state"]["status"] == "manual"
    old = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    _set(company["server"], _cid(company), created_at=old)
    assert c.post("/api/tasks", headers=H(company["admin"]), json={"title": "x", "assigned_to_user_id": company["admin_id"]}).status_code == 200
    assert c.patch("/api/workspace/plan", headers=H(company["admin"]), json={"plan": "business"}).status_code == 200


def test_trial_then_read_only_then_paid(company, billing_on):
    c, server = company["c"], company["server"]
    cid = _cid(company)
    st = c.get("/api/billing", headers=H(company["admin"])).json()
    assert st["enabled"] and st["state"]["status"] == "trialing" and st["state"]["days_left"] >= 13
    assert set(st["providers"]) == {"razorpay", "stripe"} and st["prices"]["team"]["INR"]["monthly"] == 149
    # employees see only the access state, not invoices or prices
    emp = c.get("/api/billing", headers=H(company["emp1"])).json()
    assert "invoices" not in emp and "state" in emp

    _set(server, cid, created_at=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat())
    task = {"title": "x", "assigned_to_user_id": company["emp1_id"]}
    r = c.post("/api/tasks", headers=H(company["admin"]), json=task)
    assert r.status_code == 402 and r.json()["billing_locked"] is True
    assert c.get("/api/tasks", headers=H(company["admin"])).status_code == 200          # reading still works
    assert c.patch("/api/billing/details", headers=H(company["hr"]), json={"legal_name": "Acme Pvt Ltd"}).status_code == 200
    # paid plans cannot be self-assigned while billing is on
    assert c.patch("/api/workspace/plan", headers=H(company["admin"]), json={"plan": "business"}).status_code == 409

    # forged webhook is rejected and changes nothing
    sub = {"id": "sub_1", "plan_id": "plan_team_m", "status": "active", "quantity": 10,
           "current_end": int(time.time()) + 30 * 86400, "customer_id": "cust_1", "notes": {"company_id": cid, "plan": "enterprise"}}
    assert _rzp(c, "subscription.activated", sub, secret="wrong").status_code == 400
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 402

    r = _rzp(c, "subscription.charged", sub, payment={"id": "pay_1", "invoice_id": "inv_1", "amount": 149000,
                                                       "currency": "INR", "created_at": int(time.time())})
    assert r.status_code == 200
    st = c.get("/api/billing", headers=H(company["admin"])).json()
    # the plan comes from the Razorpay plan id (team), not from the notes ("enterprise")
    assert st["subscription"]["status"] == "active" and st["state"]["locked"] is False
    assert st["subscription"]["plan"] == "team" and st["subscription"]["seats"] == 10
    assert st["invoices"][0]["amount"] == 1490.0 and st["invoices"][0]["currency"] == "INR"
    assert c.get("/api/workspace", headers=H(company["admin"])).json()["company"]["plan"] == "team"
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 200
    # a retried delivery is ignored
    assert _rzp(c, "subscription.charged", sub).json().get("duplicate") is True
    # moving to free Solo needs the subscription cancelled first
    assert c.patch("/api/workspace/plan", headers=H(company["admin"]), json={"plan": "solo"}).status_code == 409


def test_seat_cap_from_subscription(company, billing_on):
    c, server = company["c"], company["server"]
    cid = _cid(company)
    active = 7  # admin, hr, sup1, sup2, emp1, emp2, dev
    _set(server, cid, plan="team", billing={"status": "active", "seats": active, "provider": "razorpay",
                                             "subscription_id": "sub_9",
                                             "current_period_end": (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()})
    r = c.post("/api/users", headers=H(company["admin"]), json={"name": "new", "email": "new@acme.com",
                                                                "password": "password-123", "role": "employee"})
    assert r.status_code == 402 and "seat" in r.json()["detail"].lower()


def test_past_due_grace_and_cancelled_period(company, billing_on):
    c, server = company["c"], company["server"]
    cid = _cid(company)
    now = datetime.now(timezone.utc)
    task = {"title": "x", "assigned_to_user_id": company["emp1_id"]}
    _set(server, cid, billing={"status": "past_due", "current_period_end": (now - timedelta(days=2)).isoformat()})
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 200   # inside grace
    _set(server, cid, billing={"status": "past_due", "current_period_end": (now - timedelta(days=30)).isoformat()})
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 402
    _set(server, cid, billing={"status": "cancelled", "current_period_end": (now + timedelta(days=5)).isoformat()})
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 200
    _set(server, cid, billing={"status": "none", "override_until": (now + timedelta(days=300)).isoformat()},
         created_at=(now - timedelta(days=400)).isoformat())
    assert c.post("/api/tasks", headers=H(company["admin"]), json=task).status_code == 200   # enterprise override


def test_stripe_webhook_signature_subscription_and_invoice(company, billing_on):
    c = company["c"]
    cid = _cid(company)
    sub = {"id": "sub_s1", "object": "subscription", "status": "active", "customer": "cus_1",
           "current_period_end": int(time.time()) + 86400 * 30, "cancel_at_period_end": False,
           "metadata": {"company_id": cid},
           "items": {"data": [{"quantity": 12, "price": {"id": "price_team_m"}}]}}
    evt = {"id": "evt_s1", "type": "customer.subscription.updated", "data": {"object": sub}}
    assert _stripe(c, evt, secret="whsec_wrong").status_code == 400
    assert _stripe(c, evt, ts=int(time.time()) - 3600).status_code == 400   # replayed / stale
    assert _stripe(c, evt).status_code == 200
    inv = {"id": "evt_s2", "type": "invoice.paid", "data": {"object": {
        "id": "in_1", "subscription": "sub_s1", "amount_paid": 3600, "currency": "usd", "number": "A-0001",
        "hosted_invoice_url": "https://invoice.stripe.com/i/x", "status_transitions": {"paid_at": int(time.time())}}}}
    assert _stripe(c, inv).status_code == 200
    b = c.get("/api/billing", headers=H(company["admin"])).json()
    assert b["subscription"]["provider"] == "stripe" and b["subscription"]["seats"] == 12
    assert b["invoices"][0]["number"] == "A-0001" and b["invoices"][0]["amount"] == 36.0


def test_checkout_guards_and_razorpay_call(company, billing_on, monkeypatch):
    c = company["c"]
    billing = sys.modules["billing"]
    calls = []

    async def fake_http(method, url, **kw):
        calls.append((method, url, kw))
        return {"id": "sub_new", "short_url": "https://rzp.io/i/x"}
    monkeypatch.setattr(billing, "_http", fake_http)
    body = {"plan": "team", "interval": "monthly", "seats": 3, "provider": "razorpay"}
    assert c.post("/api/billing/checkout", headers=H(company["hr"]), json=body).status_code == 403
    assert c.post("/api/billing/checkout", headers=H(company["admin"]), json=body).status_code == 400  # fewer seats than people
    assert c.post("/api/billing/checkout", headers=H(company["admin"]), json={**body, "seats": 26}).status_code == 400
    assert c.post("/api/billing/checkout", headers=H(company["admin"]), json={**body, "plan": "enterprise", "seats": 10}).status_code == 400
    assert c.post("/api/billing/checkout", headers=H(company["admin"]), json={**body, "interval": "yearly", "seats": 10}).status_code == 400  # no price set
    r = c.post("/api/billing/checkout", headers=H(company["admin"]), json={**body, "seats": 10})
    assert r.status_code == 200 and r.json()["subscription_id"] == "sub_new" and r.json()["key_id"] == "rzp_test_key"
    method, url, kw = calls[-1]
    assert url.endswith("/v1/subscriptions") and kw["json"]["plan_id"] == "plan_team_m" and kw["json"]["quantity"] == 10
    # plan is NOT changed by starting checkout
    assert c.get("/api/workspace", headers=H(company["admin"])).json()["company"]["plan"] == "team"


def test_gstin_validation_and_enterprise_signup(company, billing_on):
    c = company["c"]
    assert c.patch("/api/billing/details", headers=H(company["admin"]), json={"gstin": "12345"}).status_code == 400
    r = c.patch("/api/billing/details", headers=H(company["admin"]), json={"gstin": "29abcde1234f1z5"})
    assert r.status_code == 200 and r.json()["gstin"] == "29ABCDE1234F1Z5"
    r = c.post("/api/auth/register-company", json={"company_name": "Big", "admin_name": "B", "plan": "enterprise",
                                                   "admin_email": "b@example.com", "admin_password": "password-123"})
    assert r.status_code == 400


def test_public_plans_needs_no_login(app_ctx):
    server, c = app_ctx
    r = c.get("/api/public/plans")
    assert r.status_code == 200
    body = r.json()
    assert [p["key"] for p in body["plans"]] == ["solo", "team", "business", "enterprise"]
    assert body["prices"]["business"]["USD"]["yearly"] == 50 and body["prices"]["enterprise"] is None
