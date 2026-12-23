"""Gemini 2.5 Flash helpers (google-genai SDK): daily-update parsing, digests, translations."""
import json, asyncio
from typing import List, Optional
from worklog.config import GEMINI_API_KEY, log
from worklog.database import db
from worklog.common import today_utc

# ---------- AI (Gemini 2.5 Flash — direct Google API via google-genai SDK) ----------
_gemini_client = None
def _ensure_gemini():
    global _gemini_client
    if _gemini_client is not None:
        return True
    if not GEMINI_API_KEY:
        return False
    try:
        from google import genai as _genai_pkg
        _gemini_client = _genai_pkg.Client(api_key=GEMINI_API_KEY)
        return True
    except Exception as e:
        log.warning(f"Gemini client init failed: {e}")
        return False

def _gemini_call(system: str, prompt: str) -> Optional[str]:
    """Synchronous Gemini call wrapped so callers can await via asyncio.to_thread."""
    if not _ensure_gemini():
        return None
    try:
        from google.genai import types as _genai_types
        resp = _gemini_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=_genai_types.GenerateContentConfig(system_instruction=system),
        )
        return (resp.text or "").strip()
    except Exception as e:
        log.warning(f"Gemini call failed: {e}")
        return None

async def ai_parse_update(raw_message: str, known_tasks: List[dict]) -> dict:
    """Parse a daily-update text. Returns mood_score/urgency/summary/ai_reply/language."""
    task_list_str = "\n".join([f"- {t['id']}: {t['title']}" for t in known_tasks[:30]])
    system = (
        "You are a workforce assistant. Parse an employee's daily update message and return strict JSON with keys: "
        "mood_score (int 1-5), urgency (low|medium|high), summary (one sentence), ai_reply (warm 2-sentence reply in user's language), "
        "language (ISO code: en/hi/ar/ur/bn/fr/sw). Reply ONLY with JSON, no markdown."
    )
    prompt = f"Known tasks:\n{task_list_str}\n\nEmployee message:\n{raw_message}\n\nReturn JSON only."
    text = await asyncio.to_thread(_gemini_call, system, prompt)
    if not text:
        return {"mood_score": 3, "urgency": "low", "summary": raw_message[:140], "ai_reply": "Update logged.", "language": "en"}
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 2:
            text = parts[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
    try:
        data = json.loads(text)
        return {
            "mood_score": int(data.get("mood_score", 3)),
            "urgency": data.get("urgency", "low"),
            "summary": data.get("summary", raw_message[:140]),
            "ai_reply": data.get("ai_reply", "Update logged."),
            "language": data.get("language", "en"),
        }
    except Exception as e:
        log.warning(f"AI parse JSON decode failed: {e}; raw='{text[:200]}'")
        return {"mood_score": 3, "urgency": "low", "summary": raw_message[:140], "ai_reply": "Update logged.", "language": "en"}

async def ai_digest(company_id: str) -> str:
    today = today_utc().isoformat()
    updates = await db.daily_updates.find({"company_id": company_id, "date": today}, {"_id": 0}).to_list(500)
    tasks_open = await db.tasks.count_documents({"company_id": company_id, "status": {"$ne": "done"}, "archived": {"$ne": True}})
    crit = await db.tasks.count_documents({"company_id": company_id, "priority": "critical", "status": {"$ne": "done"}, "archived": {"$ne": True}})
    avg_mood = sum([u.get("mood_score", 3) for u in updates]) / len(updates) if updates else 0
    raw_summary = f"Updates today: {len(updates)} | Avg mood: {avg_mood:.1f}/5 | Open tasks: {tasks_open} | Critical: {crit}"
    text = await asyncio.to_thread(
        _gemini_call,
        "You are an HR assistant. Write a friendly, plain-English 3-sentence digest based on today's workforce stats. No data dump.",
        raw_summary,
    )
    return text or raw_summary

async def tg_translate_reply(text: str, lang: str) -> str:
    if lang in ("en", "", None):
        return text
    out = await asyncio.to_thread(
        _gemini_call,
        f"Translate the user's text naturally into language code '{lang}'. Reply ONLY with the translation.",
        text,
    )
    return out or text
