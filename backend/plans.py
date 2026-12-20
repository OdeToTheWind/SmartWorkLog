"""Workspace plans — one product from a solopreneur to an enterprise.

No billing is wired in: the plan is a workspace setting that a Super Admin changes
(hook a billing provider's webhook to PATCH /api/workspace/plan when you add payments).
"""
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
}

_BASE = {"jarvis", "worklog", "timesheet_export", "autopilot"}

PLANS: Dict[str, Dict[str, Any]] = {
    "solo": {
        "label": "Solo", "tagline": "For freelancers & solopreneurs",
        "max_users": 1, "ai_daily": 150,
        "features": set(_BASE),
    },
    "team": {
        "label": "Team", "tagline": "For small teams up to 25",
        "max_users": 25, "ai_daily": 1000,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets"},
    },
    "business": {
        "label": "Business", "tagline": "For growing companies up to 250",
        "max_users": 250, "ai_daily": 5000,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets", "audit_export"},
    },
    "enterprise": {
        "label": "Enterprise", "tagline": "Unlimited seats, compliance controls",
        "max_users": None, "ai_daily": None,
        "features": _BASE | {"teams", "bulk_import", "team_timesheets", "audit_export", "data_retention"},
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


def plan_of(company: Optional[dict]) -> str:
    p = (company or {}).get("plan") or DEFAULT_PLAN
    return p if p in PLANS else DEFAULT_PLAN


def has_feature(company: Optional[dict], feature: str) -> bool:
    return feature in PLANS[plan_of(company)]["features"]


def settings_of(company: Optional[dict]) -> Dict[str, Any]:
    return {**DEFAULT_SETTINGS, **((company or {}).get("settings") or {})}


def public_plan(key: str) -> Dict[str, Any]:
    p = PLANS[key]
    return {"key": key, "label": p["label"], "tagline": p["tagline"], "max_users": p["max_users"],
            "ai_daily": p["ai_daily"], "features": [f for f in FEATURES if f in p["features"]]}
