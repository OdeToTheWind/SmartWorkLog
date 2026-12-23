"""Perks and allowances ledger (roadmap 4.1).

HR defines perks — meal card, travel, internet, wellness, learning, AI credits… — each with a monthly amount, an
optional cap and who gets it. On the 1st of each month every eligible person is credited (once; running it again
changes nothing). People claim against their balance; their approver or HR approves; only then is it deducted.
Every movement is a ledger row, so a balance is always the sum of its history.

AI credits: when someone has used up their monthly AI allowance (worklog/policies.py), each further request spends one
credit instead of being refused.
"""
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

import server as core
from plans import has_feature
from worklog import policies

api = core.api
TokenUser = core.TokenUser
HR = ("super_admin", "hr")
KINDS = ("meal", "travel", "internet", "wellness", "learning", "ai_credits", "other")
UNITS = ("INR", "USD", "EUR", "GBP", "credits")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _month(d: Optional[date] = None) -> str:
    return (d or core.today_utc()).strftime("%Y-%m")


def _check_month(m: Optional[str]) -> str:
    if m is None:
        return _month()
    try:
        date.fromisoformat(f"{m}-01")
    except ValueError:
        raise HTTPException(400, "month must look like 2026-04")
    return m


async def _need(u: TokenUser):
    if not has_feature(await core.get_company(u.company_id), "perks"):
        raise HTTPException(402, "Perks and allowances aren't included in your plan")


# ---------- perk types ----------
class PerkIn(BaseModel):
    name: str
    kind: str = "other"
    unit: str = "INR"
    monthly_amount: float = 0
    cap: Optional[float] = None          # balance never grows past this
    carry_over: bool = True              # False: unused balance lapses at the start of each month
    needs_receipt: bool = False
    roles: List[str] = []                # empty = everyone
    team_ids: List[str] = []             # empty = every team
    active: bool = True


def _check_perk(b: PerkIn):
    if not 1 <= len(b.name.strip()) <= 60:
        raise HTTPException(400, "Name must be 1-60 characters")
    if b.kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {KINDS}")
    if b.unit not in UNITS:
        raise HTTPException(400, f"unit must be one of {UNITS}")
    if b.kind == "ai_credits" and b.unit != "credits":
        raise HTTPException(400, "AI credits are counted in credits")
    if not 0 <= b.monthly_amount <= 1_000_000 or (b.cap is not None and b.cap < 0):
        raise HTTPException(400, "Amounts must be positive")
    if set(b.roles) - {"employee", "team_member", "developer", "supervisor", "hr", "super_admin"}:
        raise HTTPException(400, "Unknown role")


@api.get("/perks/types")
async def list_types(u: TokenUser = Depends(core.current_user)):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if u.role not in HR:
        q["active"] = True
    return await db.perk_types.find(q, {"_id": 0}).sort("name", 1).to_list(200)


@api.post("/perks/types")
async def create_type(body: PerkIn, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    _check_perk(body)
    doc = {"id": core.gen_id(), "company_id": u.company_id, **body.model_dump(), "name": body.name.strip(),
           "created_at": core.now_iso()}
    await db.perk_types.insert_one(doc)
    doc.pop("_id", None)
    await core.audit(u.company_id, "perk_type_created", u.user_id, None, None, None, doc)
    return doc


@api.patch("/perks/types/{pid}")
async def update_type(pid: str, body: PerkIn, u: TokenUser = Depends(core.require_roles(*HR))):
    old = await db.perk_types.find_one({"id": pid, "company_id": u.company_id}, {"_id": 0})
    if not old:
        raise HTTPException(404, "Perk not found")
    _check_perk(body)
    if body.unit != old["unit"] or body.kind != old["kind"]:
        raise HTTPException(409, "Kind and unit can't change once there is a ledger — add a new perk instead")
    await db.perk_types.update_one({"id": pid}, {"$set": {**body.model_dump(), "name": body.name.strip()}})
    await core.audit(u.company_id, "perk_type_changed", u.user_id, None, None, old, body.model_dump())
    return await db.perk_types.find_one({"id": pid}, {"_id": 0})


# ---------- ledger ----------
async def _post(company_id: str, user_id: str, perk: dict, kind: str, amount: float, *, month: str, note: str = "",
                by: str = "system", key: Optional[str] = None, ref: Optional[str] = None) -> bool:
    """Append one ledger row. With `key`, the same row is never written twice."""
    doc = {"id": core.gen_id(), "company_id": company_id, "user_id": user_id, "perk_id": perk["id"], "unit": perk["unit"],
           "kind": kind, "amount": round(amount, 2), "month": month, "note": note[:300], "ref": ref, "by": by,
           "created_at": core.now_iso()}
    if key:
        doc["key"] = key
        res = await db.perk_ledger.update_one({"company_id": company_id, "key": key}, {"$setOnInsert": doc}, upsert=True)
        return bool(res.upserted_id)
    await db.perk_ledger.insert_one(doc)
    return True


async def balances(company_id: str, user_id: Optional[str] = None) -> Dict[str, Dict[str, float]]:
    """{user_id: {perk_id: balance}}"""
    match: Dict[str, Any] = {"company_id": company_id}
    if user_id:
        match["user_id"] = user_id
    out: Dict[str, Dict[str, float]] = {}
    async for r in db.perk_ledger.aggregate([{"$match": match},
                                             {"$group": {"_id": {"u": "$user_id", "p": "$perk_id"}, "total": {"$sum": "$amount"}}}]):
        out.setdefault(r["_id"]["u"], {})[r["_id"]["p"]] = round(r["total"], 2)
    return out


def _eligible(perk: dict, user: dict) -> bool:
    return user.get("active", True) and (not perk["roles"] or user["role"] in perk["roles"]) and \
        (not perk["team_ids"] or user.get("team_id") in perk["team_ids"])


async def accrue(company_id: str, month: str) -> Dict[str, int]:
    """Credit this month's allowance to every eligible person. Safe to run any number of times."""
    perks = await db.perk_types.find({"company_id": company_id, "active": True}, {"_id": 0}).to_list(200)
    users = await db.users.find({"company_id": company_id, "active": True}, {"_id": 0, "id": 1, "role": 1, "team_id": 1,
                                                                             "active": 1}).to_list(100000)
    bal = await balances(company_id)
    credited = lapsed = 0
    for p in perks:
        for usr in users:
            if not _eligible(p, usr):
                continue
            if await db.perk_ledger.find_one({"company_id": company_id, "key": f"accrual:{p['id']}:{usr['id']}:{month}"}, {"_id": 1}):
                continue  # this month is already done for them (a cap can make the accrual 0, so the lapse key alone isn't enough)
            current = bal.get(usr["id"], {}).get(p["id"], 0.0)
            if not p["carry_over"] and current > 0:
                if await _post(company_id, usr["id"], p, "lapse", -current, month=month, key=f"lapse:{p['id']}:{usr['id']}:{month}",
                               note="Unused balance lapsed at month start"):
                    lapsed += 1
                    current = 0.0
            amount = p["monthly_amount"] if p["cap"] is None else max(0.0, min(p["monthly_amount"], p["cap"] - current))
            if await _post(company_id, usr["id"], p, "accrual", amount, month=month,
                                          key=f"accrual:{p['id']}:{usr['id']}:{month}", note=f"{month} allowance"):
                credited += amount > 0
    return {"credited": credited, "lapsed": lapsed}


@api.post("/perks/accrue")
async def accrue_now(month: Optional[str] = None, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    res = await accrue(u.company_id, _check_month(month))
    await core.audit(u.company_id, "perks_accrued", u.user_id, None, None, None, res)
    return res


async def _monthly_job():
    month = _month()
    for c in await db.companies.find({}, {"_id": 0}).to_list(10000):
        if has_feature(c, "perks"):
            try:
                await accrue(c["id"], month)
            except Exception:
                core.log.exception(f"perk accrual failed for {c['id']}")


core.SCHEDULED_JOBS.append((_monthly_job, {"day": 1, "hour": 0, "minute": 40}, "perks_accrue"))


@api.get("/perks/me")
async def my_perks(u: TokenUser = Depends(core.current_user)):
    perks = {p["id"]: p for p in await db.perk_types.find({"company_id": u.company_id}, {"_id": 0}).to_list(200)}
    bal = (await balances(u.company_id, u.user_id)).get(u.user_id, {})
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "role": 1, "team_id": 1, "active": 1})
    rows = [{"perk": p, "balance": bal.get(pid, 0.0)} for pid, p in perks.items()
            if pid in bal or (p["active"] and _eligible(p, me or {"role": u.role}))]
    ledger = await db.perk_ledger.find({"company_id": u.company_id, "user_id": u.user_id}, {"_id": 0, "key": 0}) \
        .sort("created_at", -1).to_list(50)
    return {"perks": sorted(rows, key=lambda r: r["perk"]["name"]), "ledger": ledger}


@api.get("/perks/balances")
async def all_balances(u: TokenUser = Depends(core.require_roles(*HR, "supervisor"))):
    scope = None if u.role in HR else set(await policies.approvee_ids(u))
    users = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    perks = {p["id"]: p["name"] for p in await db.perk_types.find({"company_id": u.company_id}, {"_id": 0}).to_list(200)}
    out = []
    for uid, per in (await balances(u.company_id)).items():
        if scope is not None and uid not in scope:
            continue
        out.append({"user_id": uid, "name": users.get(uid, "?"), "balances": {perks.get(k, k): v for k, v in per.items()}})
    return sorted(out, key=lambda r: r["name"])


class AdjustIn(BaseModel):
    user_id: str
    perk_id: str
    amount: float
    note: str


@api.post("/perks/adjust")
async def adjust(body: AdjustIn, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    perk = await db.perk_types.find_one({"id": body.perk_id, "company_id": u.company_id}, {"_id": 0})
    usr = await db.users.find_one({"id": body.user_id, "company_id": u.company_id}, {"_id": 0, "id": 1})
    if not perk or not usr:
        raise HTTPException(404, "Not found")
    if not body.note.strip() or body.amount == 0:
        raise HTTPException(400, "Give an amount and a reason")
    await _post(u.company_id, body.user_id, perk, "adjustment", body.amount, month=_month(), note=body.note, by=u.user_id)
    await core.audit(u.company_id, "perk_adjusted", u.user_id, body.user_id, None, None, body.model_dump())
    return {"balance": (await balances(u.company_id, body.user_id)).get(body.user_id, {}).get(body.perk_id, 0.0)}


# ---------- claims ----------
class ClaimIn(BaseModel):
    perk_id: str
    amount: float
    date: str
    note: str
    attachment_id: Optional[str] = None


@api.post("/perks/claims")
async def create_claim(body: ClaimIn, u: TokenUser = Depends(core.current_user)):
    await _need(u)
    perk = await db.perk_types.find_one({"id": body.perk_id, "company_id": u.company_id, "active": True}, {"_id": 0})
    if not perk or perk["kind"] == "ai_credits":
        raise HTTPException(404, "Perk not found")
    try:
        day = date.fromisoformat(body.date[:10])
    except ValueError:
        raise HTTPException(400, "Invalid date")
    if day > core.today_utc() or (core.today_utc() - day).days > 90:
        raise HTTPException(400, "Claims are for the last 90 days")
    if body.amount <= 0 or not body.note.strip():
        raise HTTPException(400, "Give an amount and what it was for")
    if perk["needs_receipt"]:
        if not body.attachment_id or not await db.attachments.find_one(
                {"id": body.attachment_id, "company_id": u.company_id, "user_id": u.user_id, "is_deleted": False}, {"_id": 1}):
            raise HTTPException(400, "This perk needs a receipt — upload it first")
    bal = (await balances(u.company_id, u.user_id)).get(u.user_id, {}).get(perk["id"], 0.0)
    pending = sum(c["amount"] for c in await db.perk_claims.find(
        {"company_id": u.company_id, "user_id": u.user_id, "perk_id": perk["id"], "status": "pending"}, {"_id": 0, "amount": 1}).to_list(500))
    if body.amount > bal - pending:
        raise HTTPException(400, f"That's more than your available balance ({round(bal - pending, 2)} {perk['unit']})")
    doc = {"id": core.gen_id(), "company_id": u.company_id, "user_id": u.user_id, "perk_id": perk["id"], "perk_name": perk["name"],
           "unit": perk["unit"], "amount": round(body.amount, 2), "date": day.isoformat(), "note": body.note.strip()[:500],
           "attachment_id": body.attachment_id, "status": "pending", "created_at": core.now_iso(), "history": []}
    await db.perk_claims.insert_one(doc)
    doc.pop("_id", None)
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "password_hash": 0})
    for aid in await policies.approvers_for(me):
        await core.notify(u.company_id, aid, "perk_claim", f"{me['name']} claimed {doc['amount']} {doc['unit']} ({perk['name']})")
    return doc


@api.get("/perks/claims")
async def list_claims(scope: str = "mine", status: Optional[str] = None, u: TokenUser = Depends(core.current_user)):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if scope == "mine":
        q["user_id"] = u.user_id
    elif u.role not in HR:
        q["user_id"] = {"$in": await policies.approvee_ids(u)}
    if status:
        q["status"] = status
    rows = await db.perk_claims.find(q, {"_id": 0}).sort("created_at", -1).to_list(1000)
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id, "id": {"$in": list({r["user_id"] for r in rows})}},
                                                             {"_id": 0, "id": 1, "name": 1}).to_list(10000)}
    for r in rows:
        r["user_name"] = names.get(r["user_id"], "?")
    return rows


class DecideIn(BaseModel):
    approve: bool
    note: Optional[str] = None


@api.post("/perks/claims/{cid}/decide")
async def decide_claim(cid: str, body: DecideIn, u: TokenUser = Depends(core.current_user)):
    claim = await db.perk_claims.find_one({"id": cid, "company_id": u.company_id}, {"_id": 0})
    if not claim:
        raise HTTPException(404, "Claim not found")
    if not await policies.can_approve(u, claim["user_id"]):
        raise HTTPException(403, "You can't decide this claim")
    if claim["status"] != "pending":
        raise HTTPException(409, f"Claim is already {claim['status']}")
    status = "approved" if body.approve else "rejected"
    if body.approve:
        bal = (await balances(u.company_id, claim["user_id"])).get(claim["user_id"], {}).get(claim["perk_id"], 0.0)
        if claim["amount"] > bal:
            raise HTTPException(409, f"Balance is now only {bal} {claim['unit']}")
        perk = await db.perk_types.find_one({"id": claim["perk_id"]}, {"_id": 0})
        await _post(u.company_id, claim["user_id"], perk, "claim", -claim["amount"], month=claim["date"][:7],
                    note=claim["note"], by=u.user_id, key=f"claim:{cid}", ref=cid)
    res = await db.perk_claims.update_one({"id": cid, "status": "pending"}, {"$set": {"status": status, "decided_by": u.user_id,
                                                                                  "decided_at": core.now_iso()},
                                                                         "$push": {"history": {"status": status, "by": u.user_id,
                                                                                               "at": core.now_iso(), "note": body.note}}})
    if not res.modified_count:
        raise HTTPException(409, "Claim was decided meanwhile")
    await core.notify(u.company_id, claim["user_id"], "perk_claim", f"Your {claim['perk_name']} claim of {claim['amount']} {claim['unit']} was {status}")
    await core.audit(u.company_id, f"perk_claim_{status}", u.user_id, claim["user_id"], None, None, {"claim": cid, "amount": claim["amount"]})
    return await db.perk_claims.find_one({"id": cid}, {"_id": 0})


async def reimbursements(company_id: str, month: str) -> Dict[str, Dict[str, float]]:
    """Approved claims dated in `month`: {user_id: {unit: total}} — used by the payroll export (roadmap 4.4)."""
    out: Dict[str, Dict[str, float]] = {}
    async for c in db.perk_claims.find({"company_id": company_id, "status": "approved", "date": {"$regex": f"^{month}"}}, {"_id": 0}):
        if c["unit"] != "credits":
            per = out.setdefault(c["user_id"], {})
            per[c["unit"]] = round(per.get(c["unit"], 0) + c["amount"], 2)
    return out


# ---------- AI credits ----------
async def _spend_ai_credits(company_id: str, user_id: str, n: int) -> bool:
    perk = await db.perk_types.find_one({"company_id": company_id, "kind": "ai_credits", "active": True}, {"_id": 0})
    if not perk:
        return False
    if (await balances(company_id, user_id)).get(user_id, {}).get(perk["id"], 0.0) < n:
        return False
    await _post(company_id, user_id, perk, "ai_use", -n, month=_month(), note=f"{n} AI request(s) beyond the allowance")
    return True


policies.AI_OVERAGE_HOOKS.append(_spend_ai_credits)


async def _ensure_indexes():
    await db.perk_ledger.create_index([("company_id", 1), ("key", 1)], unique=True,
                                      partialFilterExpression={"key": {"$type": "string"}})
    await db.perk_ledger.create_index([("company_id", 1), ("user_id", 1), ("perk_id", 1)])
    await db.perk_claims.create_index([("company_id", 1), ("user_id", 1), ("status", 1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
