"""Account deletion requests (needed for the Play Store listing, roadmap 4.7).

Accounts belong to the employer's workspace, so a person can't delete theirs outright: they ask, their HR /
Super Admin is told at once, and HR completes it with the existing right-to-delete purge (GDPR) or explains
what must be kept (e.g. payroll records required by law). The public page /account-deletion explains this for
people who can no longer sign in.
"""
from fastapi import Depends, HTTPException
from pydantic import BaseModel

import server as core

api = core.api


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


class DeletionIn(BaseModel):
    reason: str = ""


@api.post("/account/deletion-request")
async def request_deletion(body: DeletionIn, u: core.TokenUser = Depends(core.current_user)):
    if await db.deletion_requests.find_one({"user_id": u.user_id, "status": "open"}, {"_id": 1}):
        raise HTTPException(409, "You already asked — your HR team has been told")
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "name": 1})
    doc = {"id": core.gen_id(), "company_id": u.company_id, "user_id": u.user_id, "reason": body.reason.strip()[:1000],
           "status": "open", "created_at": core.now_iso()}
    await db.deletion_requests.insert_one(doc)
    admins = await db.users.find({"company_id": u.company_id, "role": {"$in": ["hr", "super_admin"]}, "active": True,
                                  "id": {"$ne": u.user_id}}, {"_id": 0, "id": 1}).to_list(50)
    for a in admins:
        await core.notify(u.company_id, a["id"], "deletion_request",
                          f"{me['name']} asked for their account and data to be deleted. Use People → GDPR delete within 30 days.")
    await core.audit(u.company_id, "account_deletion_requested", u.user_id, u.user_id, None, None, {"request": doc["id"]})
    return {"ok": True, "told": len(admins)}


@api.get("/account/deletion-requests")
async def list_requests(u: core.TokenUser = Depends(core.require_roles("hr", "super_admin"))):
    rows = await db.deletion_requests.find({"company_id": u.company_id}, {"_id": 0}).sort("created_at", -1).to_list(500)
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    for r in rows:
        r["user_name"] = names.get(r["user_id"], "(deleted)")
        if r["status"] == "open" and r["user_id"] not in names:
            r["status"] = "done"
    return rows
