"""White-label edition for HR consultancies (roadmap 4.2).

A partner is a company the owner marks with `manage.py make-partner <company_id>`. The partner brands its own
workspace (name, colour, logo, domain — the branding screens of roadmap 3.6) and creates workspaces for its clients
from the partner console. Client workspaces carry the partner's branding unless they have their own, so the
consultancy's clients see the consultancy's product.

What a partner can see of a client: its name, plan, number of active people, when it was created, the date of its
last activity and billing status — enough to invoice and to support it. Never its people, tasks, logs or leave:
for that a client adds partner staff as ordinary users in its own workspace.
"""
import secrets
import string
from typing import Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel, EmailStr

import server as core
from plans import DEFAULT_SETTINGS, PLANS

api = core.api
TokenUser = core.TokenUser
ADMINS = ("super_admin", "hr")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


async def _partner(u: TokenUser) -> dict:
    c = await core.get_company(u.company_id)
    if not ((c or {}).get("partner") or {}).get("enabled"):
        raise HTTPException(403, "This workspace isn't a partner account")
    return c


async def _last_activity(cid: str) -> Optional[str]:
    dates = []
    for coll, field in (("daily_updates", "date"), ("time_entries", "date"), ("tasks", "updated_at")):
        doc = await getattr(db, coll).find_one({"company_id": cid}, {"_id": 0, field: 1}, sort=[(field, -1)])
        if doc and doc.get(field):
            dates.append(doc[field][:10])
    return max(dates) if dates else None


@api.get("/partner")
async def partner_overview(u: TokenUser = Depends(core.require_roles(*ADMINS))):
    p = await _partner(u)
    clients = []
    async for c in db.companies.find({"partner_id": u.company_id}, {"_id": 0}).sort("name", 1):
        clients.append({"id": c["id"], "name": c["name"], "plan": c.get("plan"), "created_at": c.get("created_at"),
                        "active_people": await db.users.count_documents({"company_id": c["id"], "active": True}),
                        "last_activity": await _last_activity(c["id"]),
                        "billing_status": (c.get("billing") or {}).get("status"),
                        "own_branding": bool((c.get("branding") or {}).get("app_name"))})
    return {"partner": {"name": p["name"], "max_clients": p["partner"].get("max_clients"), "brand": await core.brand_of(u.company_id)},
            "clients": clients, "total_active_people": sum(c["active_people"] for c in clients)}


class ClientIn(BaseModel):
    company_name: str
    admin_name: str
    admin_email: EmailStr
    plan: str = "team"


def _temp_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(14))


@api.post("/partner/clients")
async def create_client(body: ClientIn, u: TokenUser = Depends(core.require_roles(*ADMINS))):
    p = await _partner(u)
    if body.plan not in PLANS or body.plan == "solo":
        raise HTTPException(400, "Choose team, business or enterprise")
    limit = p["partner"].get("max_clients")
    if limit is not None and await db.companies.count_documents({"partner_id": u.company_id}) >= limit:
        raise HTTPException(402, f"Your partner plan allows {limit} client workspaces — contact us to raise it")
    if not body.company_name.strip() or not body.admin_name.strip():
        raise HTTPException(400, "Company and admin names are required")
    email = core.norm_email(body.admin_email)
    if await db.users.find_one(core.email_query(email), {"_id": 1}):
        raise HTTPException(400, "That email already has an account")
    cid, uid, password = core.gen_id(), core.gen_id(), _temp_password()
    await db.companies.insert_one({"id": cid, "name": body.company_name.strip()[:100], "created_at": core.now_iso(),
                                   "working_days": ["mon", "tue", "wed", "thu", "fri"], "retention_months": 12,
                                   "plan": body.plan, "settings": dict(DEFAULT_SETTINGS), "partner_id": u.company_id,
                                   "terms_accepted_at": None, "created_by_partner": u.user_id})
    await db.users.insert_one({"id": uid, "company_id": cid, "name": body.admin_name.strip()[:100], "email": email,
                               "password_hash": core.hash_password(password), "role": "super_admin", "team_id": None,
                               "supervisor_id": None, "timezone": "UTC", "language": "en", "telegram_id": None,
                               "profile_photo_url": None, "streak_count": 0,
                               "notification_prefs": {"quiet_hours": None, "do_not_disturb": False}, "badges": [],
                               "created_at": core.now_iso(), "active": True, "must_change_password": True})
    await core.audit(u.company_id, "partner_client_created", u.user_id, None, None, None, {"client": cid, "plan": body.plan})
    await core.audit(cid, "workspace_created_by_partner", u.user_id, uid, None, None, {"partner": p["name"]})
    return {"client_id": cid, "admin_email": email, "temporary_password": password,
            "note": "Shown once. Send it to the client's admin privately; they're asked to change it when they first sign in."}


@api.get("/partner/usage.csv")
async def usage_csv(u: TokenUser = Depends(core.require_roles(*ADMINS))):
    import csv
    import io
    import advanced
    data = await partner_overview(u)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["client", "plan", "active_people", "created_at", "last_activity", "billing_status"])
    for c in data["clients"]:
        w.writerow([advanced._csv_safe(c["name"]), c["plan"], c["active_people"], (c["created_at"] or "")[:10], c["last_activity"] or "",
                    c["billing_status"] or ""])
    return advanced._csv_response(buf.getvalue(), f"partner_usage_{core.today_utc().isoformat()}.csv")

