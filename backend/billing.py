"""Billing: free trial, Razorpay subscriptions (India, GST invoices) and Stripe (buyers abroad).

How it fits together (roadmap 1.1):
* Billing switches on when a provider is configured (see plans.billing_enabled). Without one, nothing here is
  enforced and plans are changed by hand — the right mode for self-hosted / on-premise installs.
* Every paid plan starts with a TRIAL_DAYS free trial. Solo is free.
* A Super Admin starts checkout here; the plan and seat count change ONLY when the provider's signed webhook says
  the payment went through — the browser never decides what was paid for.
* When a trial ends unpaid, a subscription is cancelled past its period, or a payment stays failed past the grace
  period, the workspace becomes read-only (HTTP 402 on writes) until someone subscribes. Reading, exporting
  and GDPR purges keep working.
* Enterprise and invoice-billed customers are set with `python manage.py set-plan … --until …` (an override).

Provider setup is described in docs/BILLING.md.
"""
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import httpx
import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import server as core
from plans import PLANS, TRIAL_DAYS, YEARLY_MONTHS, billing_enabled, plan_of

api = core.api
TokenUser = core.TokenUser
log = core.log

GRACE_DAYS = int(os.environ.get("BILLING_GRACE_DAYS", "7"))
PAID_PLANS = ("team", "business")
INTERVALS = ("monthly", "yearly")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: Optional[float]) -> Optional[str]:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


def _parse(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------- provider configuration ----------
def razorpay_on() -> bool:
    return bool(os.environ.get("RAZORPAY_KEY_ID") and os.environ.get("RAZORPAY_KEY_SECRET"))


def stripe_on() -> bool:
    return bool(os.environ.get("STRIPE_SECRET_KEY"))


def _price_ref(provider: str, plan: str, interval: str) -> str:
    """Provider-side plan/price id, e.g. RAZORPAY_PLAN_TEAM_MONTHLY=plan_Nxyz, STRIPE_PRICE_BUSINESS_YEARLY=price_123."""
    prefix = "RAZORPAY_PLAN" if provider == "razorpay" else "STRIPE_PRICE"
    return os.environ.get(f"{prefix}_{plan.upper()}_{interval.upper()}", "")


def _plan_from_ref(provider: str, ref: str):
    """Reverse lookup — the plan comes from what was actually bought, never from client-supplied notes."""
    for plan in PAID_PLANS:
        for interval in INTERVALS:
            if ref and _price_ref(provider, plan, interval) == ref:
                return plan, interval
    return None, None


# ---------- access state ----------
def access_state(company: dict) -> Dict[str, Any]:
    """What the workspace may do right now: ok / trial / grace (warn) or locked (read-only)."""
    b = company.get("billing") or {}
    plan = plan_of(company)
    now = _now()
    out: Dict[str, Any] = {"plan": plan, "status": b.get("status") or "none", "locked": False, "reason": None,
                           "trial_ends_at": None, "days_left": None}
    if not billing_enabled():
        out.update(status="manual")
        return out
    override = _parse(b.get("override_until"))
    if override and override > now:
        out.update(status="override", days_left=(override - now).days)
        return out
    if plan == "solo" and b.get("status") not in ("active", "past_due"):
        out.update(status="free")
        return out
    period_end = _parse(b.get("current_period_end"))
    st = b.get("status")
    if st == "active":
        return out
    if st == "past_due":
        grace_end = (period_end or now) + timedelta(days=GRACE_DAYS)
        if now < grace_end:
            out.update(reason="Payment failed — update your card to avoid interruption.", days_left=(grace_end - now).days)
            return out
        out.update(locked=True, reason="Payment failed and the grace period is over.")
        return out
    if st == "cancelled":
        if period_end and now < period_end:
            out.update(reason="Subscription cancelled — access continues until the end of the paid period.",
                       days_left=(period_end - now).days)
            return out
        out.update(locked=True, reason="Your subscription has ended.")
        return out
    # no subscription yet → trial
    trial_end = _parse(company.get("trial_ends_at")) or \
        ((_parse(company.get("created_at")) or now) + timedelta(days=TRIAL_DAYS))
    out.update(status="trialing", trial_ends_at=trial_end.isoformat(), days_left=max(0, (trial_end - now).days))
    if now >= trial_end:
        out.update(status="trial_expired", locked=True, reason="Your free trial has ended.")
    return out


# Writes that must keep working while a workspace is locked.
_LOCK_EXEMPT = re.compile(r"^/api/(auth/|billing|health|telegram/webhook|cron/|users/[^/]+/purge$|workspace/plan$)")


@core.app.middleware("http")
async def billing_lock(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/") \
            and not _LOCK_EXEMPT.match(request.url.path) and billing_enabled():
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                cid = jwt.decode(auth[7:], core.JWT_SECRET, algorithms=["HS256"]).get("company_id")
            except jwt.PyJWTError:
                cid = None  # the route itself answers 401
            if cid:
                company = await core.get_company(cid)
                st = access_state(company) if company else None
                if st and st["locked"]:
                    return JSONResponse({"detail": f"{st['reason']} The workspace is read-only until a plan is "
                                                   "subscribed in Workspace → Billing.", "billing_locked": True},
                                        status_code=402)
    return await call_next(request)


# ---------- read ----------
def _prices():
    out = {}
    for k in ("solo", "team", "business", "enterprise"):
        p = PLANS[k]["price"]
        out[k] = None if p is None else {cur: {"monthly": v, "yearly": v * YEARLY_MONTHS} for cur, v in p.items()}
    return out


@api.get("/billing")
async def get_billing(u: TokenUser = Depends(core.current_user)):
    company = await core.get_company(u.company_id)
    state = access_state(company)
    out: Dict[str, Any] = {"enabled": billing_enabled(), "state": state}
    if u.role not in ("super_admin", "hr"):
        return out
    b = company.get("billing") or {}
    users = await db.users.count_documents({"company_id": u.company_id, "active": True})
    out.update({
        "providers": [p for p, on in (("razorpay", razorpay_on()), ("stripe", stripe_on())) if on],
        "prices": _prices(), "yearly_months": YEARLY_MONTHS, "trial_days": TRIAL_DAYS,
        "subscription": {k: b.get(k) for k in ("provider", "status", "plan", "interval", "seats",
                                               "current_period_end", "cancel_at_period_end")},
        "active_users": users,
        "details": company.get("billing_details") or {},
        "invoices": await db.invoices.find({"company_id": u.company_id}, {"_id": 0})
                                     .sort("paid_at", -1).to_list(24),
    })
    return out


GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


class DetailsIn(BaseModel):
    legal_name: Optional[str] = None
    gstin: Optional[str] = None
    address: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    billing_email: Optional[str] = None


@api.patch("/billing/details")
async def update_details(body: DetailsIn, u: TokenUser = Depends(core.require_roles("super_admin", "hr"))):
    d = {k: (v or "").strip()[:300] for k, v in body.model_dump().items() if v is not None}
    if d.get("gstin"):
        d["gstin"] = d["gstin"].upper()
        if not GSTIN_RE.match(d["gstin"]):
            raise HTTPException(400, "GSTIN must be 15 characters, e.g. 29ABCDE1234F1Z5")
    if d.get("billing_email") and "@" not in d["billing_email"]:
        raise HTTPException(400, "Enter a valid billing email")
    company = await core.get_company(u.company_id)
    new = {**(company.get("billing_details") or {}), **d}
    await db.companies.update_one({"id": u.company_id}, {"$set": {"billing_details": new}})
    await core.audit(u.company_id, "billing_details_updated", u.user_id, None, None, None, list(d))
    return new


# ---------- checkout ----------
class CheckoutIn(BaseModel):
    plan: str
    interval: str = "monthly"
    seats: int
    provider: str = "razorpay"


async def _http(method: str, url: str, **kw) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.request(method, url, **kw)
    if r.status_code >= 400:
        log.warning(f"billing provider error {r.status_code}: {r.text[:300]}")
        raise HTTPException(502, "The payment provider rejected the request — check the billing configuration.")
    return r.json()


def _rzp_auth():
    return (os.environ["RAZORPAY_KEY_ID"], os.environ["RAZORPAY_KEY_SECRET"])


@api.post("/billing/checkout")
async def checkout(body: CheckoutIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    if not billing_enabled():
        raise HTTPException(400, "Billing is not configured on this server")
    if body.plan not in PAID_PLANS or body.interval not in INTERVALS:
        raise HTTPException(400, "Choose the Team or Business plan, monthly or yearly")
    if body.provider not in ("razorpay", "stripe") or not (razorpay_on() if body.provider == "razorpay" else stripe_on()):
        raise HTTPException(400, "That payment method is not available")
    ref = _price_ref(body.provider, body.plan, body.interval)
    if not ref:
        raise HTTPException(400, f"No {body.provider} price is configured for {body.plan} ({body.interval})")
    company = await core.get_company(u.company_id)
    b = company.get("billing") or {}
    if b.get("status") in ("active", "past_due") and b.get("subscription_id"):
        raise HTTPException(409, "You already have a subscription — change seats or cancel it first")
    users = await db.users.count_documents({"company_id": u.company_id, "active": True})
    cap = PLANS[body.plan]["max_users"]
    if body.seats < users:
        raise HTTPException(400, f"You have {users} active people — buy at least {users} seats")
    if cap is not None and body.seats > cap:
        raise HTTPException(400, f"{PLANS[body.plan]['label']} allows up to {cap} seats")
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "email": 1, "name": 1})
    details = company.get("billing_details") or {}
    notes = {"company_id": u.company_id, "plan": body.plan, "interval": body.interval,
             "gstin": details.get("gstin", ""), "legal_name": details.get("legal_name", "")}
    if body.provider == "razorpay":
        sub = await _http("POST", "https://api.razorpay.com/v1/subscriptions", auth=_rzp_auth(), json={
            "plan_id": ref, "quantity": body.seats, "customer_notify": 1,
            "total_count": 120 if body.interval == "monthly" else 10, "notes": notes})
        await db.companies.update_one({"id": u.company_id}, {"$set": {"billing.pending_subscription_id": sub["id"]}})
        await core.audit(u.company_id, "checkout_started", u.user_id, None, None, None,
                         {"provider": "razorpay", "plan": body.plan, "seats": body.seats})
        return {"provider": "razorpay", "key_id": os.environ["RAZORPAY_KEY_ID"], "subscription_id": sub["id"],
                "short_url": sub.get("short_url"), "name": company.get("name"),
                "prefill": {"email": (me or {}).get("email"), "name": (me or {}).get("name")}}
    back = FRONTEND_URL or (core.PUBLIC_BASE_URL or "").rstrip("/")
    form = {
        "mode": "subscription", "line_items[0][price]": ref, "line_items[0][quantity]": str(body.seats),
        "success_url": f"{back}/workspace?billing=success", "cancel_url": f"{back}/workspace?billing=cancelled",
        "client_reference_id": u.company_id, "customer_email": (me or {}).get("email") or "",
        "tax_id_collection[enabled]": "true", "allow_promotion_codes": "true",
    }
    for k, v in notes.items():
        form[f"subscription_data[metadata][{k}]"] = v
    if b.get("customer_id"):
        form["customer"] = b["customer_id"]
        form.pop("customer_email")
    s = await _http("POST", "https://api.stripe.com/v1/checkout/sessions", data=form,
                    auth=(os.environ["STRIPE_SECRET_KEY"], ""))
    await core.audit(u.company_id, "checkout_started", u.user_id, None, None, None,
                     {"provider": "stripe", "plan": body.plan, "seats": body.seats})
    return {"provider": "stripe", "url": s["url"]}


class SeatsIn(BaseModel):
    seats: int


@api.post("/billing/seats")
async def change_seats(body: SeatsIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    company = await core.get_company(u.company_id)
    b = company.get("billing") or {}
    if b.get("status") not in ("active", "past_due") or not b.get("subscription_id"):
        raise HTTPException(400, "There is no active subscription")
    users = await db.users.count_documents({"company_id": u.company_id, "active": True})
    cap = PLANS[plan_of(company)]["max_users"]
    if body.seats < users or (cap is not None and body.seats > cap):
        raise HTTPException(400, f"Seats must be between {users} (active people) and {cap}")
    if b.get("provider") == "stripe":
        raise HTTPException(400, "Change seats in the Stripe billing portal")
    await _http("PATCH", f"https://api.razorpay.com/v1/subscriptions/{b['subscription_id']}", auth=_rzp_auth(),
                json={"quantity": body.seats, "schedule_change_at": "now"})
    # The seat count itself is updated by the subscription.updated webhook.
    await core.audit(u.company_id, "seats_change_requested", u.user_id, None, None, b.get("seats"), body.seats)
    return {"ok": True, "requested_seats": body.seats}


@api.post("/billing/cancel")
async def cancel(u: TokenUser = Depends(core.require_roles("super_admin"))):
    company = await core.get_company(u.company_id)
    b = company.get("billing") or {}
    if not b.get("subscription_id") or b.get("status") not in ("active", "past_due"):
        raise HTTPException(400, "There is no active subscription")
    if b.get("provider") == "stripe":
        raise HTTPException(400, "Cancel in the Stripe billing portal")
    await _http("POST", f"https://api.razorpay.com/v1/subscriptions/{b['subscription_id']}/cancel",
                auth=_rzp_auth(), json={"cancel_at_cycle_end": 1})
    await db.companies.update_one({"id": u.company_id}, {"$set": {"billing.cancel_at_period_end": True}})
    await core.audit(u.company_id, "subscription_cancel_requested", u.user_id, None, None, None, None)
    return {"ok": True}


@api.post("/billing/portal")
async def portal(u: TokenUser = Depends(core.require_roles("super_admin"))):
    company = await core.get_company(u.company_id)
    cust = (company.get("billing") or {}).get("customer_id")
    if not stripe_on() or not cust:
        raise HTTPException(400, "The billing portal is available for card subscriptions paid through Stripe")
    back = FRONTEND_URL or (core.PUBLIC_BASE_URL or "").rstrip("/")
    s = await _http("POST", "https://api.stripe.com/v1/billing_portal/sessions",
                    data={"customer": cust, "return_url": f"{back}/workspace"}, auth=(os.environ["STRIPE_SECRET_KEY"], ""))
    return {"url": s["url"]}


# ---------- webhooks ----------
async def _first_time(event_id: str, provider: str) -> bool:
    """Providers retry webhooks: record each event id once (unique index) and skip repeats."""
    if not event_id:
        return True
    if await db.billing_events.find_one({"id": f"{provider}:{event_id}"}, {"_id": 1}):
        return False
    try:
        await db.billing_events.insert_one({"id": f"{provider}:{event_id}", "at": core.now_iso()})
        return True
    except Exception:
        return False


async def _apply(company_id: str, provider: str, sub_id: str, plan: Optional[str], interval: Optional[str],
                 status: str, seats: Optional[int], period_end: Optional[str], customer_id: Optional[str] = None,
                 cancel_at_period_end: Optional[bool] = None):
    company = await core.get_company(company_id)
    if not company:
        log.warning(f"billing webhook for unknown company {company_id}")
        return
    b = company.get("billing") or {}
    if b.get("subscription_id") and b["subscription_id"] != sub_id and b.get("status") in ("active", "past_due") \
            and status != "active":
        return  # an old subscription's late event must not touch the current one
    new = {**b, "provider": provider, "subscription_id": sub_id, "status": status, "updated_at": core.now_iso()}
    for k, v in (("plan", plan), ("interval", interval), ("seats", seats), ("current_period_end", period_end),
                 ("customer_id", customer_id), ("cancel_at_period_end", cancel_at_period_end)):
        if v is not None:
            new[k] = v
    new.pop("pending_subscription_id", None)
    upd: Dict[str, Any] = {"billing": new}
    if status == "active" and plan and plan != company.get("plan"):
        upd["plan"] = plan
        await core.audit(company_id, "plan_changed", "billing", None, None, {"plan": company.get("plan")},
                         {"plan": plan, "via": provider})
    await db.companies.update_one({"id": company_id}, {"$set": upd})
    if status != b.get("status"):
        await core.audit(company_id, "billing_status", "billing", None, None, b.get("status"), status)
        for admin in await db.users.find({"company_id": company_id, "role": "super_admin", "active": True},
                                         {"_id": 0, "id": 1}).to_list(10):
            msg = {"active": f"Subscription active — {PLANS.get(plan or plan_of(company), {}).get('label', '')} plan.",
                   "past_due": "A subscription payment failed. Update your payment method in Workspace → Billing.",
                   "cancelled": "Your subscription was cancelled."}.get(status)
            if msg:
                await core.notify(company_id, admin["id"], "billing", msg)


async def _invoice(company_id: str, provider: str, inv_id: str, amount_minor: int, currency: str,
                   url: Optional[str], number: Optional[str], paid_at: Optional[str]):
    if not inv_id:
        return
    await db.invoices.update_one({"id": f"{provider}:{inv_id}"}, {"$set": {
        "id": f"{provider}:{inv_id}", "company_id": company_id, "provider": provider, "number": number or inv_id,
        "amount": round((amount_minor or 0) / 100, 2), "currency": (currency or "").upper(), "url": url,
        "paid_at": paid_at or core.now_iso()}}, upsert=True)


_RZP_STATUS = {"active": "active", "authenticated": "pending", "pending": "past_due", "halted": "past_due",
               "cancelled": "cancelled", "completed": "cancelled", "expired": "cancelled", "paused": "past_due"}


@api.post("/billing/webhook/razorpay")
async def razorpay_webhook(request: Request):
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    raw = await request.body()
    sig = request.headers.get("x-razorpay-signature", "")
    if not secret or not hmac.compare_digest(hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(), sig):
        raise HTTPException(400, "Invalid signature")
    if not await _first_time(request.headers.get("x-razorpay-event-id", ""), "razorpay"):
        return {"ok": True, "duplicate": True}
    evt = json.loads(raw)
    payload = evt.get("payload") or {}
    sub = (payload.get("subscription") or {}).get("entity") or {}
    if not sub:
        return {"ok": True, "ignored": evt.get("event")}
    notes = sub.get("notes") or {}
    cid = notes.get("company_id")
    if not cid:
        return {"ok": True, "ignored": "no company"}
    plan, interval = _plan_from_ref("razorpay", sub.get("plan_id", ""))
    status = _RZP_STATUS.get(sub.get("status", ""), "pending")
    if status == "pending":
        return {"ok": True}
    await _apply(cid, "razorpay", sub["id"], plan, interval, status, sub.get("quantity"),
                 _iso(sub.get("current_end")), sub.get("customer_id"))
    pay = (payload.get("payment") or {}).get("entity") or {}
    if evt.get("event") == "subscription.charged" and pay:
        await _invoice(cid, "razorpay", pay.get("invoice_id") or pay.get("id"), pay.get("amount"),
                       pay.get("currency"), None, pay.get("invoice_id"), _iso(pay.get("created_at")))
    return {"ok": True}


def _stripe_verify(raw: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
    parts: Dict[str, list] = {}
    for item in header.split(","):
        k, _, v = item.partition("=")
        parts.setdefault(k.strip(), []).append(v.strip())
    try:
        ts = int(parts.get("t", ["0"])[0])
    except ValueError:
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, v1) for v1 in parts.get("v1", []))


_STRIPE_STATUS = {"active": "active", "trialing": "active", "past_due": "past_due", "unpaid": "past_due",
                  "canceled": "cancelled", "incomplete_expired": "cancelled", "incomplete": "pending",
                  "paused": "past_due"}


@api.post("/billing/webhook/stripe")
async def stripe_webhook(request: Request):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    raw = await request.body()
    if not secret or not _stripe_verify(raw, request.headers.get("stripe-signature", ""), secret):
        raise HTTPException(400, "Invalid signature")
    evt = json.loads(raw)
    if not await _first_time(evt.get("id", ""), "stripe"):
        return {"ok": True, "duplicate": True}
    obj = (evt.get("data") or {}).get("object") or {}
    typ = evt.get("type", "")
    if typ.startswith("customer.subscription."):
        cid = (obj.get("metadata") or {}).get("company_id")
        if not cid:
            return {"ok": True, "ignored": "no company"}
        item = ((obj.get("items") or {}).get("data") or [{}])[0]
        plan, interval = _plan_from_ref("stripe", (item.get("price") or {}).get("id", ""))
        status = "cancelled" if typ.endswith(".deleted") else _STRIPE_STATUS.get(obj.get("status", ""), "pending")
        if status == "pending":
            return {"ok": True}
        period_end = obj.get("current_period_end") or item.get("current_period_end")
        await _apply(cid, "stripe", obj["id"], plan, interval, status, item.get("quantity"), _iso(period_end),
                     obj.get("customer"), bool(obj.get("cancel_at_period_end")))
    elif typ == "invoice.paid":
        sub_id = obj.get("subscription") or ((obj.get("parent") or {}).get("subscription_details") or {}).get("subscription")
        company = await db.companies.find_one({"billing.subscription_id": sub_id}, {"_id": 0, "id": 1}) if sub_id else None
        cid = (company or {}).get("id") or \
            (((obj.get("parent") or {}).get("subscription_details") or {}).get("metadata") or {}).get("company_id")
        if cid:
            await _invoice(cid, "stripe", obj.get("id"), obj.get("amount_paid"), obj.get("currency"),
                           obj.get("hosted_invoice_url"), obj.get("number"),
                           _iso((obj.get("status_transitions") or {}).get("paid_at")))
    return {"ok": True}


async def _ensure_indexes():
    try:
        await db.billing_events.create_index("id", unique=True)
        await db.invoices.create_index([("company_id", 1), ("paid_at", -1)])
        await db.companies.create_index("billing.subscription_id", sparse=True)
    except Exception as e:  # pragma: no cover
        log.warning(f"billing indexes: {e}")

core.STARTUP_HOOKS.append(_ensure_indexes)


@api.get("/public/plans")
async def public_plans():
    """Unauthenticated: plan catalogue and prices for the public pricing page."""
    from plans import PLAN_ORDER, FEATURES, public_plan
    return {"plans": [public_plan(k) for k in PLAN_ORDER], "feature_labels": FEATURES, "prices": _prices(),
            "yearly_months": YEARLY_MONTHS, "trial_days": TRIAL_DAYS, "billing_enabled": billing_enabled(),
            "demo_enabled": os.environ.get("DEMO_ENABLED", "true").lower() == "true"}
