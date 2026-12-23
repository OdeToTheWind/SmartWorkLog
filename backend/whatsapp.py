"""WhatsApp (roadmap 3.2) and chat commands shared by Telegram and WhatsApp.

WhatsApp uses Meta's WhatsApp Business Cloud API. It goes live once these are set (see docs/WHATSAPP.md):
    WHATSAPP_TOKEN            permanent access token of the WhatsApp Business app
    WHATSAPP_PHONE_NUMBER_ID  the sending number's id
    WHATSAPP_APP_SECRET       app secret — every webhook call is checked against X-Hub-Signature-256
    WHATSAPP_VERIFY_TOKEN     any random string, typed into Meta's webhook settings

Linking: in the app a person presses "Link WhatsApp" and gets an 8-digit code, then sends "LINK 12345678" to the
company number from their own phone. That proves the number is theirs, so nobody can attach someone else's phone.

Messages run through the same command handler as Telegram (worklog/telegram_bot.py): daily updates in any
language, /tasks, /newtask, /log 2h …, /jarvis …, /pending, plus the commands added here for both channels:
    /requests            leave and timesheets waiting for you
    /ok <code>           approve one       /no <code> [reason]   send it back / reject
    /in [mode]           check in (office, remote, field, client)      /out   check out
"""
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from fastapi import Depends, HTTPException, Query, Request, Response

import advanced
import server as core
from worklog import attendance, policies, telegram_bot

api = core.api
TokenUser = core.TokenUser
log = core.log

WA_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
WA_PHONE_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
WA_APP_SECRET = os.environ.get("WHATSAPP_APP_SECRET", "")
WA_VERIFY = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
GRAPH = "https://graph.facebook.com/v20.0"
LINK_MINUTES = 10
MAX_LINK_FAILS = 5  # wrong codes per number per hour
MODE_LABEL = {"office": "Office", "remote": "Remote", "field": "Field", "client_site": "Client site"}


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def enabled() -> bool:
    return bool(WA_TOKEN and WA_PHONE_ID and WA_APP_SECRET)


def wa_send(to: str, text: str) -> bool:
    if not enabled():
        log.info(f"[WA MOCK] → …{to[-4:]}: {text[:120]}")
        return False
    try:
        r = requests.post(f"{GRAPH}/{WA_PHONE_ID}/messages", timeout=10,
                          headers={"Authorization": f"Bearer {WA_TOKEN}"},
                          json={"messaging_product": "whatsapp", "to": to, "type": "text",
                                "text": {"body": text[:4096], "preview_url": False}})
        return r.status_code == 200
    except Exception as e:
        log.warning(f"WA send failed: {e.__class__.__name__}")
        return False


async def wa_send_async(to: str, text: str) -> bool:
    import asyncio
    return await asyncio.to_thread(wa_send, to, text)


# ---------- linking ----------
@api.post("/whatsapp/link")
async def start_link(u: TokenUser = Depends(core.current_user)):
    code = f"{secrets.randbelow(10**8):08d}"
    await db.whatsapp_links.delete_many({"user_id": u.user_id})
    await db.whatsapp_links.insert_one({"user_id": u.user_id, "company_id": u.company_id, "code": code,
                                        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=LINK_MINUTES)).isoformat()})
    return {"code": code, "send": f"LINK {code}", "expires_in_minutes": LINK_MINUTES, "live": enabled(),
            "number": os.environ.get("WHATSAPP_DISPLAY_NUMBER", "")}


@api.delete("/whatsapp/link")
async def unlink(u: TokenUser = Depends(core.current_user)):
    await db.users.update_one({"id": u.user_id}, {"$unset": {"whatsapp_id": "", "whatsapp_last_inbound": ""}})
    return {"ok": True}


@api.get("/whatsapp/status")
async def status(u: TokenUser = Depends(core.current_user)):
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "whatsapp_id": 1})
    wid = (me or {}).get("whatsapp_id")
    return {"live": enabled(), "linked": bool(wid), "number_ending": wid[-4:] if wid else None,
            "display_number": os.environ.get("WHATSAPP_DISPLAY_NUMBER", "")}


async def _try_link(wa_id: str, text: str) -> Optional[str]:
    m = re.match(r"^\s*link\s+(\d{6,8})\s*$", text, re.I)
    if not m:
        return None
    now = datetime.now(timezone.utc)
    hour_ago = (now - timedelta(hours=1)).isoformat()
    if await db.whatsapp_link_fails.count_documents({"wa_id": wa_id, "at": {"$gte": hour_ago}}) >= MAX_LINK_FAILS:
        return "Too many wrong codes from this number. Try again in an hour."
    rec = await db.whatsapp_links.find_one({"code": m.group(1)}, {"_id": 0})
    if not rec or rec["expires_at"] < now.isoformat():
        await db.whatsapp_link_fails.insert_one({"wa_id": wa_id, "at": now.isoformat()})
        return "That code is wrong or has expired. Get a new one in the app: Profile → Link WhatsApp."
    await db.users.update_many({"whatsapp_id": wa_id, "id": {"$ne": rec["user_id"]}}, {"$unset": {"whatsapp_id": ""}})
    await db.users.update_one({"id": rec["user_id"]}, {"$set": {"whatsapp_id": wa_id}})
    await db.whatsapp_links.delete_many({"user_id": rec["user_id"]})
    await core.audit(rec["company_id"], "whatsapp_linked", rec["user_id"], rec["user_id"], None, None, {"number_ending": wa_id[-4:]})
    return "✅ WhatsApp linked! Send your daily update any time, or try: /tasks, /log 2h website, /in office, /requests"


# ---------- webhook ----------
@api.get("/whatsapp/webhook")
async def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                 challenge: str = Query("", alias="hub.challenge")):
    if not WA_VERIFY or mode != "subscribe" or not hmac.compare_digest(token, WA_VERIFY):
        raise HTTPException(403, "Verification failed")
    return Response(content=challenge, media_type="text/plain")


def _signature_ok(raw: bytes, header: Optional[str]) -> bool:
    if not WA_APP_SECRET or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(WA_APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[7:], expected)


@api.post("/whatsapp/webhook")
async def inbound(req: Request):
    raw = await req.body()
    if not _signature_ok(raw, req.headers.get("x-hub-signature-256")):
        raise HTTPException(401, "Bad signature")
    body = json.loads(raw or b"{}")
    handled = 0
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            for msg in (change.get("value") or {}).get("messages", []) or []:
                if msg.get("type") != "text":
                    continue
                try:  # Meta retries deliveries: handle each message id once
                    await db.whatsapp_seen.insert_one({"_id": msg["id"], "at": datetime.now(timezone.utc)})
                except Exception:
                    continue
                await _handle(str(msg.get("from", "")), (msg.get("text") or {}).get("body", ""))
                handled += 1
    return {"ok": True, "handled": handled}


async def _handle(wa_id: str, text: str):
    if not wa_id or not text.strip():
        return
    linked = await _try_link(wa_id, text)
    if linked:
        await wa_send_async(wa_id, linked)
        return
    user = await db.users.find_one({"whatsapp_id": wa_id, "active": True}, {"_id": 0, "password_hash": 0})
    if not user:
        await wa_send_async(wa_id, "Hi! This number isn't linked to a WorkLog account yet. In the app open "
                                   "Profile → Link WhatsApp and send the code it shows, like: LINK 123456")
        return
    await db.users.update_one({"id": user["id"]}, {"$set": {"whatsapp_last_inbound": core.now_iso()}})
    user["_channel"] = "whatsapp"
    try:
        reply = await telegram_bot._tg_handle_command(user, text)
    except Exception:
        log.exception("WA handler error")
        reply = "Sorry — something went wrong on my side."
    lang = user.get("language", "en")
    if lang and lang != "en":
        reply = await telegram_bot.tg_translate_reply(reply, lang)
    await wa_send_async(wa_id, reply)


# ---------- chat commands for both channels ----------
async def _requests(u: TokenUser) -> list:
    """Pending leave and timesheets this person may decide, oldest first, with short codes."""
    ids = await policies.approvee_ids(u) if u.role not in ("hr", "super_admin") else None
    q = {"company_id": u.company_id, "status": {"$in": ["pending", "submitted"]}, "user_id": {"$ne": u.user_id}}
    if ids is not None:
        q["user_id"] = {"$in": ids}
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    out = []
    for lv in await db.leaves.find({**q, "status": "pending"}, {"_id": 0}).sort("created_at", 1).to_list(50):
        out.append({"code": "L" + lv["id"][:5], "kind": "leave", "id": lv["id"],
                    "text": f"{names.get(lv['user_id'], '?')}: {lv.get('leave_type')} {lv['start_date']}→{lv['end_date']}"
                            + (f" ({lv['days']:g} d)" if lv.get("days") else "")})
    for t in await db.timesheets.find({**q, "status": "submitted"}, {"_id": 0}).sort("submitted_at", 1).to_list(50):
        out.append({"code": "T" + t["id"][:5], "kind": "timesheet", "id": t["id"],
                    "text": f"{names.get(t['user_id'], '?')}: week of {t['week_start']}, {t['total_minutes'] / 60:.1f} h"})
    return out


async def _chat_hook(user_doc: dict, text: str) -> Optional[str]:
    raw = text.strip()
    low = raw.lower()
    u = advanced.token_user_of(user_doc)
    if low in ("/requests", "requests"):
        items = await _requests(u)
        if not items:
            return "Nothing waiting for you. 🎉"
        return "*Waiting for you:*\n" + "\n".join(f"• {i['code']} — {i['text']}" for i in items) + \
               "\n\nReply /ok <code> to approve or /no <code> <reason> to send back."
    m = re.match(r"^/(ok|no)\s+([lt][0-9a-f]{5})\s*(.*)$", raw, re.I | re.S)
    if m:
        code = m.group(2).upper()[0] + m.group(2).lower()[1:]
        item = next((i for i in await _requests(u) if i["code"] == code), None)
        if not item:
            return "I couldn't find that request. Send /requests to see the list."
        ok, note = m.group(1).lower() == "ok", (m.group(3) or "").strip() or None
        try:
            if item["kind"] == "leave":
                from worklog.routes_updates import approve_leave
                from worklog.common import LeaveApproveIn
                await approve_leave(item["id"], LeaveApproveIn(approved=ok, note=note), u)
            else:
                import projects
                await projects.decide_week(item["id"], projects.DecideIn(approved=ok, note=note), u)
        except HTTPException as e:
            return str(e.detail)
        return f"{'✅ Approved' if ok else '↩️ Sent back'}: {item['text']}"
    m = re.match(r"^/in(?:\s+(\w+))?$", low)
    if m:
        modes = {"office": "office", "remote": "remote", "home": "remote", "wfh": "remote", "field": "field",
                 "client": "client_site", "site": "client_site"}
        pol = await policies.effective(user_doc)
        mode = modes.get(m.group(1) or "", pol["work_modes"][0])
        try:
            await attendance.check_in(attendance.CheckInIn(mode=mode), u)
        except HTTPException as e:
            return str(e.detail)
        return f"✅ Checked in · {MODE_LABEL.get(mode, mode)}"
    if low in ("/out", "/checkout"):
        try:
            s = await attendance.check_out(attendance.CheckOutIn(), u)
        except HTTPException as e:
            return str(e.detail)
        return f"👋 Checked out · {s['minutes'] / 60:.1f} h today in this session"
    return None


core.TELEGRAM_COMMAND_HOOKS.append(_chat_hook)


async def _ensure_indexes():
    await db.whatsapp_links.create_index("code")
    await db.whatsapp_links.create_index("user_id")
    await db.users.create_index("whatsapp_id", sparse=True)
    await db.whatsapp_seen.create_index("at", expireAfterSeconds=3 * 86400)
    await db.whatsapp_link_fails.create_index("wa_id")


core.STARTUP_HOOKS.append(_ensure_indexes)
