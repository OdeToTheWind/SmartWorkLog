"""Two-way Telegram bot (live once TELEGRAM_BOT_TOKEN is set)."""
import json, asyncio, requests, hmac
from fastapi import Depends, HTTPException, Request, Header
from pydantic import BaseModel
from typing import Optional, Dict, Any
from datetime import datetime, timezone, timedelta, date
from worklog.config import TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET, log
from worklog.database import db
from worklog.common import TELEGRAM_COMMAND_HOOKS, TokenUser, api, audit, current_user, gen_id, notify, now_iso, today_utc
from worklog.ai import _gemini_call, ai_parse_update, tg_translate_reply

# ---------- TELEGRAM BOT (live once TELEGRAM_BOT_TOKEN env set) ----------
class TelegramLinkIn(BaseModel):
    telegram_id: Optional[str] = None  # backward compat: legacy field
    telegram_username: Optional[str] = None  # @handle (without or with @)
    telegram_chat_id: Optional[str] = None  # numeric chat_id

@api.post("/telegram/link")
async def link_telegram(body: TelegramLinkIn, u: TokenUser = Depends(current_user)):
    """Link Telegram identity to current user. Accepts username and/or numeric chat_id.
    `telegram_id` (legacy) is treated as username if it starts with '@', else as chat_id.
    A username/chat id can belong to only one account, so nobody can hijack someone else's chat."""
    updates: Dict[str, Any] = {}
    if body.telegram_username:
        updates["telegram_username"] = _norm_tg_username(body.telegram_username)
    if body.telegram_chat_id:
        updates["telegram_chat_id"] = str(body.telegram_chat_id).strip()
    if body.telegram_id:
        v = body.telegram_id.strip()
        if v.startswith("@"):
            updates["telegram_username"] = _norm_tg_username(v)
        elif v.lstrip("-").isdigit():
            updates["telegram_chat_id"] = v
        else:
            raise HTTPException(400, "telegram_id must be an @username or a numeric chat id")
    if not updates:
        raise HTTPException(400, "Provide telegram_username and/or telegram_chat_id")
    if "telegram_chat_id" in updates and not updates["telegram_chat_id"].lstrip("-").isdigit():
        raise HTTPException(400, "telegram_chat_id must be numeric")
    clash_q = [{k: v} for k, v in updates.items()] + [{"telegram_id": v} for v in updates.values()]
    if await db.users.find_one({"$or": clash_q, "id": {"$ne": u.user_id}}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "That Telegram account is already linked to another user")
    await db.users.update_one({"id": u.user_id}, {"$set": updates})
    return {"ok": True, "updated": updates}

def _norm_tg_username(u: str) -> str:
    """Normalise '@QuestSong' / 'QuestSong' → '@questsong' (lowercase, leading @)."""
    if not u: return u
    u = u.strip()
    if not u.startswith("@"):
        u = "@" + u
    return u.lower()

def _tg_chat_id_of(user: dict) -> Optional[str]:
    """Return the best chat_id we have for a user (numeric preferred)."""
    cid = user.get("telegram_chat_id") or user.get("telegram_id")
    if not cid:
        return None
    cid = str(cid).strip()
    return cid if (cid.lstrip("-").isdigit() or cid.startswith("@")) else None

def tg_send(chat_id: str, text: str) -> bool:
    """Send a Telegram message. chat_id must be numeric — fail silently for usernames/phones."""
    if not TELEGRAM_BOT_TOKEN:
        log.info(f"[TG MOCK] → {chat_id}: {text[:120]}")
        return False
    if not chat_id:
        return False
    cid = str(chat_id).strip()
    # Bot API requires numeric chat_id for private users (or @channel for channels)
    if not (cid.lstrip("-").isdigit() or cid.startswith("@")):
        log.info(f"[TG SKIP] non-numeric chat_id '{cid}' — waiting for /start to capture it")
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        r = requests.post(url, json={"chat_id": cid, "text": text, "parse_mode": "Markdown"}, timeout=10)
        if r.status_code == 400:
            # Usually unbalanced Markdown from user/AI text — resend as plain text
            r = requests.post(url, json={"chat_id": cid, "text": text}, timeout=10)
        return r.status_code == 200
    except Exception as e:
        log.warning(f"TG send failed: {e.__class__.__name__}")  # never log the URL (contains the bot token)
        return False

async def tg_send_async(chat_id: Optional[str], text: str) -> bool:
    return await asyncio.to_thread(tg_send, chat_id, text)

async def _tg_handle_command(user: dict, text: str) -> str:
    """Returns the reply text. Handles role-aware commands."""
    cmd = text.strip().lower()
    # Normalise slash commands → keyword form
    SLASH_MAP = {
        "/tasks": "my tasks", "/task": "my tasks", "/mytasks": "my tasks",
        "/acknowledge": "acknowledge", "/ack": "acknowledge",
        "/leave": "leave tomorrow", "/teamstatus": "team status",
        "/teammood": "team mood today", "/pendingleaves": "pending leaves",
        "/criticaltasks": "critical tasks",
    }
    # Special: /newtask handled below — keep raw, do NOT map it
    if raw_command := text.strip().split()[0].lower() if text.strip() else "":
        if raw_command in ("/newtask", "/task") and len(text.strip().split()) > 1:
            pass  # will be handled by NEW_PREFIXES below
        elif cmd in SLASH_MAP:
            cmd = SLASH_MAP[cmd]
    else:
        if cmd in SLASH_MAP:
            cmd = SLASH_MAP[cmd]
    role = user["role"]
    cid = user["company_id"]
    name = user["name"]

    for hook in TELEGRAM_COMMAND_HOOKS:
        hooked = await hook(user, text)
        if hooked is not None:
            return hooked

    if cmd in ("/start", "start", "hi", "hello"):
        return (f"Hi {name}! I'm your WorkLog assistant. Try:\n"
                "• /tasks — list your open tasks\n"
                "• /newtask <title> — add a new task (or 'new task: review Q4 budget by Friday, high')\n"
                "• /acknowledge — acknowledge a critical task\n"
                "• /leave — request leave for tomorrow\n"
                "• Or just describe your day in any language and I'll log it.")

    # ── NEW TASK creation ──
    NEW_PREFIXES = ("/newtask ", "/newtask\n", "/task ", "/task\n",
                    "new task:", "newtask:", "add task:", "create task:", "task:")
    raw = text.strip()
    raw_low = raw.lower()
    prefix_hit = None
    for p in NEW_PREFIXES:
        if raw_low.startswith(p):
            prefix_hit = p; break
    if cmd in ("/newtask", "/task", "newtask", "new task", "add task"):
        return ("To add a task send:\n`/newtask Review Q4 budget by Friday, high priority`\n"
                "Or simply: `new task: prep slides for Monday`")
    if prefix_hit:
        # Strip the prefix from the original text (preserve case)
        body_text = raw[len(prefix_hit):].strip()
        if not body_text:
            return "Please include a title — e.g. `/newtask Prep deck for Monday`"
        # Role gating mirrors POST /api/tasks
        if role == "team_member":
            return "Team Members can only create *shared* tasks. Please use the web app for that."
        # Try AI extraction; fall back to plain title
        title, priority, due_iso, task_type = body_text, "medium", None, "general"
        ai_out = None
        try:
            ai_out = await asyncio.to_thread(
                _gemini_call,
                ("You extract task fields from one short message. Return strict JSON with keys: "
                 "title (string), priority (low|medium|high|critical, default medium), "
                 "due_date_iso (YYYY-MM-DD or null), task_type (technical|operational|hr|general, default general). "
                 "If user says 'tomorrow' use tomorrow's date in ISO. Reply ONLY JSON."),
                f"Today is {today_utc().isoformat()}. Message: {body_text}",
            )
        except Exception:
            ai_out = None
        if ai_out:
            t = ai_out.strip()
            if t.startswith("```"):
                parts = t.split("```")
                if len(parts) >= 2:
                    t = parts[1]
                    if t.startswith("json"): t = t[4:]
                    t = t.strip()
            try:
                data = json.loads(t)
                title = (data.get("title") or body_text).strip()
                pr = (data.get("priority") or "medium").lower()
                if pr in ("low","medium","high","critical"):
                    priority = pr
                due_iso = data.get("due_date_iso")
                try:
                    due_iso = date.fromisoformat(str(due_iso)[:10]).isoformat() if due_iso else None
                except ValueError:
                    due_iso = None
                tt = (data.get("task_type") or "general").lower()
                if tt in ("technical","operational","hr","general"):
                    task_type = tt
            except Exception:
                pass
        # Employee cannot self-set Critical
        if role == "employee" and priority == "critical":
            priority = "high"
        # Developer constraint: only technical tasks
        if role == "developer" and task_type != "technical":
            task_type = "technical"
        tid = gen_id()
        doc = {
            "id": tid, "company_id": cid,
            "title": title, "description": "",
            "assigned_to_user_id": user["id"], "created_by_user_id": user["id"],
            "team_id": user.get("team_id"),
            "status": "todo", "priority": priority, "type": task_type,
            "due_date": due_iso,
            "is_recurring": False, "recurrence_rule": None,
            "is_shared": False, "shared_with_user_ids": [],
            "blocker_text": None, "acknowledged_at": None, "archived": False,
            "created_at": now_iso(), "updated_at": now_iso(),
        }
        await db.tasks.insert_one(doc)
        await audit(cid, "task_created", user["id"], user["id"], tid, None,
                    {"title": title, "priority": priority, "via": "telegram"})
        due_str = f" · due {due_iso}" if due_iso else ""
        return (f"✅ Task created\n"
                f"*{title}*\n"
                f"Priority: `{priority.upper()}` · Type: `{task_type}`{due_str}\n"
                "Send /tasks to see your full list.")

    if cmd in ("my tasks", "/tasks", "tasks"):
        tasks = await db.tasks.find({"company_id": cid, "assigned_to_user_id": user["id"],
                                      "archived": {"$ne": True}, "status": {"$ne": "done"}},
                                     {"_id": 0}).sort("priority", 1).to_list(20)
        if not tasks: return "You have no open tasks. Enjoy the break ☕"
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        tasks.sort(key=lambda t: order.get(t["priority"], 4))
        lines = [f"*Your open tasks ({len(tasks)}):*"]
        for t in tasks[:10]:
            lines.append(f"• [{t['priority'].upper()}] {t['title']}")
        return "\n".join(lines)

    if cmd in ("acknowledge", "ack"):
        crit = await db.tasks.find_one({"company_id": cid, "assigned_to_user_id": user["id"],
                                         "priority": "critical", "status": {"$ne": "done"},
                                         "acknowledged_at": None}, {"_id": 0})
        if not crit: return "No unacknowledged critical tasks."
        await db.tasks.update_one({"id": crit["id"]}, {"$set": {"acknowledged_at": now_iso()}})
        return f"✅ Acknowledged: {crit['title']}"

    # Exact commands only — a daily update like "I'll leave early" must not file a leave request
    if cmd in ("leave tomorrow", "leave", "request leave") and role in ("employee","team_member","developer","supervisor"):
        # quick leave register for tomorrow
        tomorrow = (today_utc() + timedelta(days=1)).isoformat()
        lid = gen_id()
        if await db.leaves.find_one({"company_id": cid, "user_id": user["id"], "start_date": tomorrow, "status": {"$in": ["pending", "approved"]}}, {"_id": 0, "id": 1}):
            return f"You already have a leave request for {tomorrow}."
        await db.leaves.insert_one({"id": lid, "company_id": cid, "user_id": user["id"],
                                     "start_date": tomorrow, "end_date": tomorrow,
                                     "leave_type": "personal", "reason": "Requested via Telegram",
                                     "status": "pending", "created_at": now_iso()})
        sup_id = user.get("supervisor_id")
        if sup_id:
            await notify(cid, sup_id, "leave_requested", f"{name} requested leave for {tomorrow} via Telegram")
        return f"Leave request submitted for {tomorrow}. Awaiting supervisor approval."

    if role in ("supervisor", "hr", "super_admin") and "team status" in cmd:
        today_ = today_utc().isoformat()
        if role == "supervisor":
            team = await db.users.find({"company_id": cid, "supervisor_id": user["id"], "active": True}, {"_id": 0, "id": 1, "name": 1}).to_list(500)
        else:
            team = await db.users.find({"company_id": cid, "role": {"$nin": ["super_admin"]}, "active": True}, {"_id": 0, "id": 1, "name": 1}).to_list(5000)
        ups = await db.daily_updates.find({"company_id": cid, "date": today_,
                                            "user_id": {"$in": [t["id"] for t in team]}},
                                           {"_id": 0}).to_list(500)
        upd_ids = {u["user_id"] for u in ups}
        avg = round(sum([u.get("mood_score",3) for u in ups])/len(ups), 2) if ups else 0
        return f"*Team status today:*\nMembers: {len(team)}\nUpdates submitted: {len(ups)}\nAvg mood: {avg}/5\nMissing: {len(team)-len(upd_ids)}"

    if role in ("hr", "super_admin") and "team mood" in cmd:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
        ups = await db.daily_updates.find({"company_id": cid, "date": {"$gte": cutoff}},
                                           {"_id": 0}).to_list(1000)
        if not ups: return "No mood data in last 7 days."
        avg = round(sum([u.get("mood_score",3) for u in ups])/len(ups), 2)
        low = [u for u in ups if u.get("mood_score", 3) <= 2]
        return f"*7-day mood:* avg {avg}/5 across {len(ups)} updates. Low-mood entries: {len(low)}"

    if role in ("hr", "super_admin") and "pending leaves" in cmd:
        leaves = await db.leaves.find({"company_id": cid, "status": "pending"}, {"_id": 0}).to_list(100)
        if not leaves: return "No pending leave requests."
        lines = ["*Pending leave requests:*"]
        for l in leaves[:10]:
            usr = await db.users.find_one({"id": l["user_id"], "company_id": cid}, {"_id": 0, "name": 1}) or {}
            lines.append(f"• {usr.get('name','?')}: {l['start_date']} → {l['end_date']}")
        return "\n".join(lines)

    if role in ("supervisor", "hr", "super_admin") and "critical tasks" in cmd:
        crit_q: Dict[str, Any] = {"company_id": cid, "priority": "critical", "status": {"$ne": "done"}, "archived": {"$ne": True}}
        if role == "supervisor":
            reports = await db.users.find({"company_id": cid, "supervisor_id": user["id"]}, {"_id": 0, "id": 1}).to_list(5000)
            crit_q["assigned_to_user_id"] = {"$in": [r["id"] for r in reports] + [user["id"]]}
        crits = await db.tasks.find(crit_q, {"_id": 0}).to_list(50)
        if not crits: return "No critical tasks right now. 🎉"
        lines = [f"*{len(crits)} critical tasks:*"]
        for t in crits[:10]:
            assignee = await db.users.find_one({"id": t["assigned_to_user_id"], "company_id": cid}, {"_id": 0, "name": 1}) or {}
            lines.append(f"• {t['title']} → {assignee.get('name','?')}")
        return "\n".join(lines)

    # Default: free-text daily update → parse via AI
    tasks = await db.tasks.find({"company_id": cid, "assigned_to_user_id": user["id"],
                                  "archived": {"$ne": True}}, {"_id": 0}).to_list(50)
    ai = await ai_parse_update(text, tasks)
    today_ = today_utc().isoformat()
    await db.daily_updates.update_one(
        {"company_id": cid, "user_id": user["id"], "date": today_},
        {"$set": {"id": gen_id(), "company_id": cid, "user_id": user["id"], "date": today_,
                  "raw_message": text, "mood_score": ai["mood_score"], "urgency": ai["urgency"],
                  "ai_summary": ai["summary"], "ai_reply": ai["ai_reply"], "language": ai["language"],
                  "submitted_at": now_iso(), "completed_task_ids": [], "in_progress_task_ids": []}},
        upsert=True)
    return ai["ai_reply"]

@api.post("/telegram/webhook")
async def telegram_webhook(req: Request, x_telegram_bot_api_secret_token: Optional[str] = Header(None)):
    """Telegram inbound updates. Auto-captures numeric chat_id when a known-username user sends /start.
    Only Telegram knows TELEGRAM_WEBHOOK_SECRET (we pass it in setWebhook), so forged requests are rejected."""
    if not TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(503, "Telegram bot not configured")
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(x_telegram_bot_api_secret_token, TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(401, "Bad webhook secret")
    body = await req.json()
    msg = body.get("message") or body.get("edited_message") or {}
    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    chat_id = str(chat.get("id", "")) if chat.get("id") is not None else ""
    username_raw = frm.get("username") or chat.get("username") or ""
    username = _norm_tg_username(username_raw) if username_raw else ""
    text = msg.get("text", "")
    if not chat_id or not text:
        return {"ok": True, "ignored": True}
    if chat.get("type") not in (None, "private"):
        return {"ok": True, "ignored": True}  # group chats would expose personal data to the group

    # 1) Look up by numeric chat_id
    user = await db.users.find_one({"telegram_chat_id": chat_id, "active": True}, {"_id": 0, "password_hash": 0})
    auto_captured = False

    # 2) Fall back to legacy telegram_id storing the numeric id
    if not user:
        user = await db.users.find_one({"telegram_id": chat_id, "active": True}, {"_id": 0, "password_hash": 0})
        if user:
            await db.users.update_one({"id": user["id"]}, {"$set": {"telegram_chat_id": chat_id}})
            user["telegram_chat_id"] = chat_id

    # 3) Auto-capture: look up by username and bind numeric chat_id
    if not user and username:
        user = await db.users.find_one(
            {"$or": [{"telegram_username": username}, {"telegram_id": username}], "active": True},
            {"_id": 0, "password_hash": 0},
        )
        if user:
            await db.users.update_one({"id": user["id"]}, {"$set": {"telegram_chat_id": chat_id, "telegram_username": username}})
            user["telegram_chat_id"] = chat_id
            user["telegram_username"] = username
            auto_captured = True
            log.info(f"[TG AUTO-LINK] {username} → user {user.get('id')}")

    if not user:
        await tg_send_async(
            chat_id,
            "Hi! I don't recognise this Telegram account yet.\n\n"
            "1. Open the WorkLog app → History/Profile page\n"
            f"2. Set your Telegram username to @{username_raw} (or paste this chat id: {chat_id})\n"
            "3. Then send /start again — I'll bind automatically."
        )
        return {"ok": True, "unlinked": True}

    cmd = text.strip().lower()
    if auto_captured and cmd in ("/start", "start", "hi", "hello"):
        welcome = (
            f"✅ Telegram linked, {user['name']}!\n\n"
            "Try these commands:\n"
            "• /tasks — your open tasks\n"
            "• /newtask <title> — add a new task (e.g. /newtask Prep deck by Friday, high)\n"
            "• /acknowledge — acknowledge a critical task\n"
            "• /leave — request leave for tomorrow\n"
            "• Or just type your daily update in any language."
        )
        lang = user.get("language", "en")
        if lang != "en":
            welcome = await tg_translate_reply(welcome, lang)
        await tg_send_async(chat_id, welcome)
        return {"ok": True, "auto_linked": True}

    try:
        reply = await _tg_handle_command(user, text)
    except Exception:
        log.exception("TG handler error")
        reply = "Sorry — something went wrong on my side."
    lang = user.get("language", "en")
    if lang and lang != "en":
        reply = await tg_translate_reply(reply, lang)
    await tg_send_async(chat_id, reply)
    return {"ok": True, "mocked": not bool(TELEGRAM_BOT_TOKEN), "auto_linked": auto_captured}
