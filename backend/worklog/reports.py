"""Daily digest, weekly PDF, Make.com cron endpoints, SLA widget, GDPR purge."""
import asyncio, io, requests, hmac
from fastapi import Depends, HTTPException, Request, Query, Header
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
from worklog.config import APP_NAME, MAKE_DIGEST_WEBHOOK_URL, MAKE_WEBHOOK_SECRET, MAKE_WEEKLY_PDF_WEBHOOK_URL, PUBLIC_BASE_URL, log
from worklog.database import db
from worklog.common import TokenUser, api, brand_of, audit, current_user, gen_id, notify, now_iso, require_roles, supervised_ids, today_utc
from worklog.ai import ai_digest
from worklog.files import delete_object, put_object
from worklog.telegram_bot import _tg_chat_id_of, tg_send_async

# ---------- MAKE.COM CRON ENDPOINTS ----------
def _require_make_secret(secret: Optional[str]):
    if not MAKE_WEBHOOK_SECRET:
        raise HTTPException(503, "Cron endpoints disabled: MAKE_WEBHOOK_SECRET is not set")
    if not secret or not hmac.compare_digest(secret, MAKE_WEBHOOK_SECRET):
        raise HTTPException(401, "Invalid Make.com webhook secret")

def _make_secret_dep(x_make_secret: Optional[str] = Header(None), secret: Optional[str] = Query(None)):
    """Prefer the X-Make-Secret header; ?secret= is still accepted for existing scenarios (it ends up in access logs)."""
    _require_make_secret(x_make_secret or secret)

def _push_to_make(url: str, payload: dict) -> bool:
    if not url:
        return False
    try:
        r = requests.post(url, json=payload, timeout=15)
        return r.status_code < 400
    except Exception as e:
        log.warning(f"Make.com push failed: {e}")
        return False

_HR_FIELDS = {"_id": 0, "id": 1, "name": 1, "company_id": 1, "telegram_id": 1, "telegram_chat_id": 1, "telegram_username": 1, "email": 1}

async def _deliver_digest(cid: str, company_name: str, hrs: List[dict], extra: Optional[dict] = None) -> dict:
    """Generate one company's digest, notify its HR users in-app + Telegram, and push to Make.com."""
    text = await ai_digest(cid)
    for h in hrs:
        await notify(cid, h["id"], "daily_digest", text)
        chat = _tg_chat_id_of(h)
        if chat:
            await tg_send_async(chat, f"*Daily Digest — {company_name}*\n\n{text}")
    brand = await brand_of(cid)
    pushed = await asyncio.to_thread(_push_to_make, MAKE_DIGEST_WEBHOOK_URL, {
        "type": "daily_digest", "company_id": cid, "company_name": company_name, "digest": text, "branding": brand,
        "hr_recipients": [{"name": h["name"], "email": h.get("email"), "telegram_id": h.get("telegram_id"),
                           "telegram_chat_id": h.get("telegram_chat_id"), "telegram_username": h.get("telegram_username")} for h in hrs],
        "generated_at": now_iso(), **(extra or {}),
    })
    return {"digest": text, "make_pushed": pushed, "hr_count": len(hrs)}

@api.post("/cron/generate-digest", dependencies=[Depends(_make_secret_dep)])
async def cron_generate_digest(req: Request, company_id: Optional[str] = Query(None)):
    """Called by Make.com. Two modes:
    1. Legacy: ?company_id=... → digest for one company.
    2. Timezone mode: body {"timezone": "Asia/Kolkata"} → digest for every company that has at least one HR/super_admin in that timezone, delivered to those HRs.
    """
    tz = None
    try:
        body = await req.json()
        tz = body.get("timezone") if isinstance(body, dict) else None
    except Exception:
        tz = None

    if tz:
        hr_users = await db.users.find({"timezone": tz, "role": {"$in": ["hr", "super_admin"]}, "active": True}, _HR_FIELDS).to_list(500)
        by_company: Dict[str, list] = {}
        for h in hr_users:
            by_company.setdefault(h["company_id"], []).append(h)
        results = []
        for cid, hrs in by_company.items():
            company = await db.companies.find_one({"id": cid}, {"_id": 0, "name": 1}) or {"name": "?"}
            r = await _deliver_digest(cid, company["name"], hrs, {"timezone": tz})
            results.append({"company": company["name"], "hr_count": len(hrs), "digest_chars": len(r["digest"])})
        return {"ok": True, "timezone": tz, "companies": len(by_company), "hr_users_matched": len(hr_users), "results": results}

    if not company_id:
        raise HTTPException(400, "company_id required when no timezone provided")
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "name": 1})
    if not company:
        raise HTTPException(404, "Company not found")
    hrs = await db.users.find({"company_id": company_id, "role": {"$in": ["hr", "super_admin"]}, "active": True}, _HR_FIELDS).to_list(50)
    r = await _deliver_digest(company_id, company["name"], hrs)
    return {"digest": r["digest"], "delivered_to": len(hrs)}

async def _run_digest_for_all_companies():
    """Scheduler job: digest per company → HR users + Make.com."""
    companies = await db.companies.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
    results = []
    for c in companies:
        try:
            hrs = await db.users.find({"company_id": c["id"], "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
            await _deliver_digest(c["id"], c["name"], hrs)
            results.append({"company_id": c["id"], "ok": True})
        except Exception as e:
            log.exception(f"Digest failed for {c['id']}")
            results.append({"company_id": c["id"], "ok": False, "error": str(e)})
    return results

def _render_weekly_pdf(company_name: str, ups: List[dict], tasks_done: int, digest: str,
                       color: Optional[str] = None, logo: Optional[bytes] = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import cm
    blockers = sum(1 for x in ups if x.get("blocker_text"))
    avg_mood = round(sum([x.get("mood_score", 3) for x in ups]) / len(ups), 2) if ups else 0
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4); w, h = A4; y = h - 2*cm
    if color:
        from reportlab.lib.colors import HexColor
        cv.setFillColor(HexColor(color)); cv.rect(0, h - 0.6*cm, w, 0.6*cm, stroke=0, fill=1); cv.setFillColorRGB(0, 0, 0)
    if logo:
        try:
            from reportlab.lib.utils import ImageReader
            cv.drawImage(ImageReader(io.BytesIO(logo)), w - 5*cm, h - 2.6*cm, width=3*cm, height=1.5*cm,
                         preserveAspectRatio=True, mask="auto")
        except Exception:
            pass  # a logo that can't be drawn must not stop the report
    cv.setFont("Helvetica-Bold", 18); cv.drawString(2*cm, y, f"{company_name} — Weekly Report"); y -= 1*cm
    cv.setFont("Helvetica", 10); cv.drawString(2*cm, y, f"Week ending {today_utc().isoformat()}"); y -= 1.2*cm
    cv.setFont("Helvetica-Bold", 12); cv.drawString(2*cm, y, "Summary"); y -= 0.7*cm
    cv.setFont("Helvetica", 11)
    for line in [f"Daily updates submitted: {len(ups)}", f"Tasks completed: {tasks_done}",
                 f"Blockers reported: {blockers}", f"Average mood (1-5): {avg_mood}"]:
        cv.drawString(2.3*cm, y, line); y -= 0.6*cm
    y -= 0.4*cm
    cv.setFont("Helvetica-Bold", 12); cv.drawString(2*cm, y, "AI digest"); y -= 0.7*cm
    cv.setFont("Helvetica", 10)
    for chunk in [digest[i:i+95] for i in range(0, len(digest), 95)]:
        cv.drawString(2.3*cm, y, chunk); y -= 0.5*cm
        if y < 3*cm: break
    cv.showPage(); cv.save()
    return buf.getvalue()

async def _weekly_pdf_for_company(cid: str, company_name: str) -> dict:
    """Build, store and deliver one company's weekly PDF. Shared by the scheduler, the admin button and the cron endpoint."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
    ups = await db.daily_updates.find({"company_id": cid, "date": {"$gte": cutoff}}, {"_id": 0}).to_list(5000)
    tasks_done = await db.tasks.count_documents({"company_id": cid, "status": "done", "updated_at": {"$gte": cutoff}})
    digest = await ai_digest(cid)
    brand = await brand_of(cid, with_logo=True)
    pdf_bytes = await asyncio.to_thread(_render_weekly_pdf, brand["name"] or company_name, ups, tasks_done, digest,
                                        brand.get("primary_color"), brand.pop("logo_bytes", None))
    day = today_utc().isoformat()
    result = await asyncio.to_thread(put_object, f"{APP_NAME}/{cid}/reports/{day}-{gen_id()[:8]}.pdf", pdf_bytes, "application/pdf")
    fid = gen_id()
    await db.attachments.insert_one({
        "id": fid, "company_id": cid, "user_id": "system",
        "storage_path": result["path"], "original_filename": f"weekly-report-{day}.pdf",
        "content_type": "application/pdf", "size": len(pdf_bytes),
        "task_id": None, "daily_update_date": None,
        "is_deleted": False, "created_at": now_iso(), "report": True,
    })
    file_url = f"{PUBLIC_BASE_URL}/api/files/{fid}" if PUBLIC_BASE_URL else f"/api/files/{fid}"
    hrs = await db.users.find({"company_id": cid, "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
    for hr_u in hrs:
        await notify(cid, hr_u["id"], "weekly_report", f"Weekly PDF report ready: /api/files/{fid}")
        chat = _tg_chat_id_of(hr_u)
        if chat:
            await tg_send_async(chat, f"Weekly report ready 📊\n{file_url}")
    blockers = sum(1 for x in ups if x.get("blocker_text"))
    avg_mood = round(sum([x.get("mood_score", 3) for x in ups]) / len(ups), 2) if ups else 0
    await asyncio.to_thread(_push_to_make, MAKE_WEEKLY_PDF_WEBHOOK_URL, {
        "type": "weekly_pdf", "company_id": cid, "company_name": company_name, "branding": brand,
        "file_id": fid, "file_url": file_url, "size_bytes": len(pdf_bytes),
        "stats": {"updates": len(ups), "tasks_done": tasks_done, "blockers": blockers, "avg_mood": avg_mood},
        "hr_recipients": [{"name": h["name"], "email": h.get("email"), "telegram_id": h.get("telegram_id")} for h in hrs],
        "generated_at": now_iso(),
    })
    return {"ok": True, "file_id": fid, "size": len(pdf_bytes)}

async def _run_weekly_pdf_for_all_companies():
    companies = await db.companies.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
    results = []
    for c in companies:
        try:
            results.append({"company_id": c["id"], **(await _weekly_pdf_for_company(c["id"], c["name"]))})
        except Exception as e:
            log.exception(f"Weekly PDF failed for {c.get('id')}")
            results.append({"company_id": c["id"], "ok": False, "error": str(e)})
    return results

@api.post("/admin/run-digest-now")
async def admin_run_digest(u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    """Manually trigger digest for this company (testing helper)."""
    company = await db.companies.find_one({"id": u.company_id}, {"_id": 0, "name": 1}) or {"name": "?"}
    hrs = await db.users.find({"company_id": u.company_id, "role": "hr", "active": True}, _HR_FIELDS).to_list(50)
    return await _deliver_digest(u.company_id, company["name"], hrs)

@api.post("/admin/run-weekly-pdf-now")
async def admin_run_weekly(u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    """Manually trigger the weekly PDF for the caller's company only."""
    company = await db.companies.find_one({"id": u.company_id}, {"_id": 0, "name": 1}) or {"name": "?"}
    try:
        res = await _weekly_pdf_for_company(u.company_id, company["name"])
    except HTTPException:
        raise
    except Exception as e:
        log.exception("Weekly PDF failed")
        raise HTTPException(502, f"Weekly PDF failed: {e.__class__.__name__}")
    return {"results": [res], "succeeded": 1}

@api.post("/cron/generate-weekly-pdf", dependencies=[Depends(_make_secret_dep)])
async def cron_weekly_pdf(company_id: str = Query(...)):
    """Called by Make.com Friday 6pm. Generates PDF report, uploads to storage, returns file id."""
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "name": 1})
    if not company:
        raise HTTPException(404, "Company not found")
    return await _weekly_pdf_for_company(company_id, company["name"])

# ---------- HR CRITICAL SLA WIDGET ----------
@api.get("/dashboard/sla")
async def critical_sla(u: TokenUser = Depends(require_roles("hr", "super_admin", "supervisor"))):
    """Average acknowledgement time for Critical tasks (the differentiator metric)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    scope: Dict[str, Any] = {"company_id": u.company_id, "priority": "critical"}
    if u.role == "supervisor":
        scope["assigned_to_user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    crits = await db.tasks.find({**scope, "acknowledged_at": {"$ne": None}, "updated_at": {"$gte": cutoff}}, {"_id": 0}).to_list(2000)
    times = []
    for t in crits:
        try:
            esc = await db.priority_changes.find_one({"task_id": t["id"], "company_id": u.company_id, "new_priority": "critical"},
                                                       sort=[("timestamp", -1)])
            start = datetime.fromisoformat(esc["timestamp"] if esc else t["created_at"])
            ack = datetime.fromisoformat(t["acknowledged_at"])
            if ack >= start:
                times.append((ack - start).total_seconds() / 60.0)  # minutes
        except Exception:
            continue
    unacked = await db.tasks.count_documents({**scope, "acknowledged_at": None, "status": {"$ne": "done"}, "archived": {"$ne": True}})
    avg_ack_min = round(sum(times) / len(times), 1) if times else 0
    over_30min = sum(1 for t in times if t > 30)
    return {
        "avg_ack_minutes": avg_ack_min,
        "total_critical_30d": len(crits),
        "over_30min_count": over_30min,
        "currently_unacknowledged": unacked,
        "compliance_pct": round(100 * (len(times) - over_30min) / len(times), 1) if times else 100.0,
    }

@api.get("/dashboard/mood-trend")
async def mood_trend(days: int = 30, u: TokenUser = Depends(current_user)):
    """Returns daily aggregate mood for charts. Scoped by role."""
    days = max(1, min(days, 366))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": cutoff}}
    if u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    elif u.role == "supervisor":
        q["user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    ups = await db.daily_updates.find(q, {"_id": 0, "date": 1, "mood_score": 1, "user_id": 1}).to_list(20000)
    bydate: Dict[str, list] = {}
    for u_ in ups:
        bydate.setdefault(u_["date"], []).append(u_.get("mood_score", 3))
    return [{"date": d, "avg_mood": round(sum(v)/len(v), 2), "count": len(v)} for d, v in sorted(bydate.items())]

# ---------- GDPR — Right to Delete ----------
class GDPRConfirm(BaseModel):
    confirmation_text: str  # must equal "DELETE PERMANENTLY"

@api.delete("/users/{user_id}/purge")
async def gdpr_purge(user_id: str, body: GDPRConfirm, u: TokenUser = Depends(require_roles("hr", "super_admin"))):
    """Two-step destructive purge of all data for a user. Irreversible."""
    if body.confirmation_text != "DELETE PERMANENTLY":
        raise HTTPException(400, "Confirmation phrase mismatch")
    if user_id == u.user_id:
        raise HTTPException(400, "You cannot purge your own account")
    target = await db.users.find_one({"id": user_id, "company_id": u.company_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "User not found")
    if target["role"] == "super_admin":
        raise HTTPException(403, "Cannot purge super_admin")
    cid = u.company_id
    # Files: hard-delete from object storage, then drop the records
    files = await db.attachments.find({"company_id": cid, "user_id": user_id}, {"_id": 0, "storage_path": 1}).to_list(10000)
    storage_deleted = 0
    for f in files:
        if await asyncio.to_thread(delete_object, f.get("storage_path")):
            storage_deleted += 1
    res = {
        "user": (await db.users.delete_one({"id": user_id, "company_id": cid})).deleted_count,
        "tasks": (await db.tasks.delete_many({"company_id": cid, "assigned_to_user_id": user_id})).deleted_count,
        "daily_updates": (await db.daily_updates.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "notifications": (await db.notifications.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "leaves": (await db.leaves.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "audit_log": (await db.audit_log.delete_many({"company_id": cid, "$or": [{"performed_by_user_id": user_id}, {"target_user_id": user_id}]})).deleted_count,
        "attachments": (await db.attachments.delete_many({"company_id": cid, "user_id": user_id})).deleted_count,
        "attachments_storage_deleted": storage_deleted,
    }
    # Remove dangling references to the purged user
    await db.tasks.update_many({"company_id": cid, "shared_with_user_ids": user_id}, {"$pull": {"shared_with_user_ids": user_id}})
    await db.users.update_many({"company_id": cid, "supervisor_id": user_id}, {"$set": {"supervisor_id": None}})
    await db.teams.update_many({"company_id": cid, "supervisor_id": user_id}, {"$set": {"supervisor_id": None}})
    await audit(cid, "gdpr_purge", u.user_id, None, None, None, res, "GDPR right-to-delete")
    return {"ok": True, "purged": res}
