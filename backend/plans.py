"""Workspace plans — one product from a solopreneur to an enterprise.

No billing is wired in: the plan is a workspace setting that a Super Admin changes
(hook a billing provider's webhook to PATCH /api/workspace/plan when you add payments).
"""
import os
from typing import Optional, Dict, Any

FEATURES = {
    "jarvis": "Jarvis AI assistant (chat + voice, Telegram)",
    "worklog": "Timers, manual time entries, AI-written work logs",
    "timesheet_export": "Export your own timesheet (CSV)",
    "autopilot": "Ultron autopilot: risk detection + suggested actions",
    "teams": "Teams, supervisors, leave approvals",
    "bulk_import": "Bulk CSV import of people",
    "team_timesheets": "Managers see and export their team's timesheets",
    "audit_export": "Audit log export (CSV)",
    "data_retention": "Automatic data-retention policy",
    "custom_fields": "Custom fields and report templates",
    "branding": "Your logo, colours, subdomain and branded reports",
    "perks": "Perks and allowances ledger",
    "shifts": "Shift rosters",
    "payroll_export": "Payroll export (Tally, Keka, greytHR)",
    "reviews": "Goals and review cycles",
}
PHASE4 = {"perks", "shifts", "payroll_export", "reviews"}
# Sold separately on any paid plan (included in Enterprise). A company's `addons` list switches them on.
ADDONS = {"branding": {"INR": 1999, "USD": 25}}  # per month, per workspace

_BASE = {"jarvis", "worklog", "timesheet_export", "autopilot"}

PLANS: Dict[str, Dict[str, Any]] = {
    "solo": {
        "ai_monthly_per_person": 3000,  # roadmap 2.6, scaled by role in worklog/policies.py
        "price": {"INR": 0, "USD": 0}, "self_serve": True,
        "label": "Solo", "tagline": "For freelancers & solopreneurs",
        "max_users": 1, "ai_daily": 150,
        "features": set(_BASE),
    },
    "team": {
        "ai_monthly_per_person": 600,  # roadmap 2.6, scaled by role in worklog/policies.py
        "price": {"INR": 149, "USD": 3}, "self_serve": True,
        "label": "Team", "tagline": "For small teams up to 25",
        "max_users": 25, "ai_daily": 1000,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets"},
    },
    "business": {
        "ai_monthly_per_person": 1000,  # roadmap 2.6, scaled by role in worklog/policies.py
        "price": {"INR": 249, "USD": 5}, "self_serve": True,
        "label": "Business", "tagline": "For growing companies up to 250",
        "max_users": 250, "ai_daily": 5000,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets", "audit_export", "custom_fields"} | PHASE4,
    },
    "enterprise": {
        "ai_monthly_per_person": None,  # roadmap 2.6, scaled by role in worklog/policies.py
        "price": None, "self_serve": False,
        "label": "Enterprise", "tagline": "Unlimited seats, compliance controls",
        "max_users": None, "ai_daily": None,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets", "audit_export", "data_retention", "custom_fields",
                             "branding"} | PHASE4,
    },
}
PLAN_ORDER = ["solo", "team", "business", "enterprise"]
DEFAULT_PLAN = "team"  # companies created before plans existed are treated as Team

DEFAULT_SETTINGS: Dict[str, Any] = {
    "auto_timer": True,           # start a timer when you move your task to In progress
    "autopilot_enabled": True,
    "workday_hours": 8,
    "overload_hours_week": 50,
    "retention_days": None,       # enterprise only; None = keep forever
}


# Per user per month, starting prices from the sales plan. Yearly billing = 10 months (2 months free).
YEARLY_MONTHS = 10
TRIAL_DAYS = int(os.environ.get("TRIAL_DAYS", "14"))


def billing_enabled() -> bool:
    """Billing (trials, payments, read-only lock) is enforced only when a payment provider is configured;
    without one — self-hosted, on-premise, or before launch — plans are changed by hand."""
    return bool(os.environ.get("RAZORPAY_KEY_ID") and os.environ.get("RAZORPAY_KEY_SECRET")) \
        or bool(os.environ.get("STRIPE_SECRET_KEY"))


def seat_limit(company: Optional[dict]) -> Optional[int]:
    """The plan's seat cap, further limited by the seats bought on a paid subscription."""
    limit = PLANS[plan_of(company)]["max_users"]
    b = (company or {}).get("billing") or {}
    if (b.get("status") in ("active", "past_due") or b.get("override_until")) and b.get("seats"):
        limit = b["seats"] if limit is None else min(limit, b["seats"])
    return limit


def plan_of(company: Optional[dict]) -> str:
    p = (company or {}).get("plan") or DEFAULT_PLAN
    return p if p in PLANS else DEFAULT_PLAN


def has_feature(company: Optional[dict], feature: str) -> bool:
    if feature in PLANS[plan_of(company)]["features"]:
        return True
    if feature == "branding" and ((company or {}).get("partner") or {}).get("enabled"):
        return True  # white-label partners (roadmap 4.2) always brand their own workspace
    return feature in ADDONS and feature in ((company or {}).get("addons") or []) and plan_of(company) != "solo"


def settings_of(company: Optional[dict]) -> Dict[str, Any]:
    return {**DEFAULT_SETTINGS, **((company or {}).get("settings") or {})}


def public_plan(key: str) -> Dict[str, Any]:
    p = PLANS[key]
    return {"key": key, "label": p["label"], "tagline": p["tagline"], "max_users": p["max_users"],
            "ai_daily": p["ai_daily"], "ai_monthly_per_person": p["ai_monthly_per_person"], "price": p["price"], "self_serve": p["self_serve"], "features": [f for f in FEATURES if f in p["features"]]}
