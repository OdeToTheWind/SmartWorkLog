"""Calendar import (roadmap 3.3): meetings from Google Calendar or Outlook become work-log suggestions.

No provider app is needed. Each person either
  • saves their calendar's private iCal link once (Google: Settings → your calendar → "Secret address in iCal
    format"; Outlook: Settings → Calendar → Shared calendars → Publish a calendar → ICS link), or
  • uploads an .ics export.
The app lists the meetings in a range as suggestions; the person ticks which to log (and can pick a project).
Logged meetings get a stable id per meeting occurrence, so logging the same one twice never doubles it.

Only https links on known calendar hosts are fetched (CALENDAR_HOSTS adds more), so the server can't be pointed at
internal addresses. The saved link is a secret: it is never sent back in full.

    PUT/DELETE /api/calendar/feed     GET /api/calendar/suggestions?start&end     POST /api/calendar/upload
    POST /api/calendar/log
"""
import asyncio
import hashlib
import os
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import urlparse

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel

import advanced
import server as core

api = core.api
TokenUser = core.TokenUser
ALLOWED_HOSTS = {"calendar.google.com", "outlook.office365.com", "outlook.live.com", "outlook.office.com",
                 *[h.strip().lower() for h in os.environ.get("CALENDAR_HOSTS", "").split(",") if h.strip()]}
MAX_ICS = 5_000_000
MAX_RANGE_DAYS = 31


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


def _check_url(url: str) -> str:
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if p.scheme != "https" or host not in ALLOWED_HOSTS:
        raise HTTPException(400, "Use the https iCal link from Google Calendar or Outlook")
    return url.strip()


def _parse(ics: str, start: date, end: date) -> List[dict]:
    """Timed meetings between start and end (inclusive), recurring ones expanded. All-day items are skipped."""
    import icalendar
    import recurring_ical_events
    try:
        cal = icalendar.Calendar.from_ical(ics)
    except Exception:
        raise HTTPException(400, "That isn't a valid calendar (.ics) file")
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end + timedelta(days=1)):
        s, e = ev.get("DTSTART"), ev.get("DTEND")
        if not s or not isinstance(s.dt, datetime):
            continue  # all-day
        sd = s.dt if s.dt.tzinfo else s.dt.replace(tzinfo=timezone.utc)
        ed = (e.dt if e and isinstance(e.dt, datetime) else sd + timedelta(hours=1))
        ed = ed if ed.tzinfo else ed.replace(tzinfo=timezone.utc)
        minutes = round((ed - sd).total_seconds() / 60)
        if minutes < 5 or minutes > 12 * 60:
            continue
        if str(ev.get("STATUS", "")).upper() == "CANCELLED" or str(ev.get("TRANSP", "")).upper() == "TRANSPARENT":
            continue
        uid = str(ev.get("UID", "")) or f"{ev.get('SUMMARY')}-{sd.isoformat()}"
        key = hashlib.sha1(f"{uid}|{sd.astimezone(timezone.utc).isoformat()}".encode()).hexdigest()[:24]
        out.append({"key": key, "title": str(ev.get("SUMMARY", "Meeting"))[:200],
                    "start": sd.astimezone(timezone.utc).isoformat(), "end": ed.astimezone(timezone.utc).isoformat(),
                    "date": sd.astimezone(timezone.utc).date().isoformat(), "minutes": minutes})
    out.sort(key=lambda x: x["start"])
    return out[:500]


def _range(start: Optional[str], end: Optional[str]):
    e = advanced._parse_day(end, "end") if end else core.today_utc()
    s = advanced._parse_day(start, "start") if start else e - timedelta(days=6)
    if s > e or (e - s).days > MAX_RANGE_DAYS:
        raise HTTPException(400, f"Choose a range of up to {MAX_RANGE_DAYS} days")
    if e > core.today_utc():
        raise HTTPException(400, "Meetings can be logged up to today")
    return s, e


async def _mark_logged(u: TokenUser, items: List[dict]) -> List[dict]:
    ids = [f"cal-{i['key']}" for i in items]
    done = {x["id"] for x in await db.time_entries.find({"user_id": u.user_id, "id": {"$in": ids}}, {"_id": 0, "id": 1}).to_list(1000)}
    for i in items:
        i["logged"] = f"cal-{i['key']}" in done
    return items


class FeedIn(BaseModel):
    url: str


@api.put("/calendar/feed")
async def save_feed(body: FeedIn, u: TokenUser = Depends(core.current_user)):
    await advanced._require_worklog(u)
    url = _check_url(body.url)
    await db.users.update_one({"id": u.user_id}, {"$set": {"calendar_feed": url}})
    return {"ok": True, "host": urlparse(url).hostname}


@api.delete("/calendar/feed")
async def delete_feed(u: TokenUser = Depends(core.current_user)):
    await db.users.update_one({"id": u.user_id}, {"$unset": {"calendar_feed": ""}})
    return {"ok": True}


@api.get("/calendar/feed")
async def feed_status(u: TokenUser = Depends(core.current_user)):
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "calendar_feed": 1})
    url = (me or {}).get("calendar_feed")
    return {"connected": bool(url), "host": urlparse(url).hostname if url else None}


async def _fetch(url: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as c:
            r = await c.get(_check_url(url), headers={"Accept": "text/calendar"})
    except httpx.HTTPError:
        raise HTTPException(502, "Couldn't reach your calendar — try again shortly")
    if r.status_code != 200:
        raise HTTPException(502, f"Your calendar link answered {r.status_code}; copy a fresh link from your calendar settings")
    if len(r.content) > MAX_ICS:
        raise HTTPException(413, "Calendar too large")
    return r.text


@api.get("/calendar/suggestions")
async def suggestions(start: Optional[str] = None, end: Optional[str] = None, u: TokenUser = Depends(core.current_user)):
    await advanced._require_worklog(u)
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "calendar_feed": 1})
    if not (me or {}).get("calendar_feed"):
        raise HTTPException(404, "Connect your calendar first (or upload an .ics file)")
    s, e = _range(start, end)
    items = await asyncio.to_thread(_parse, await _fetch(me["calendar_feed"]), s, e)
    return {"start": s.isoformat(), "end": e.isoformat(), "meetings": await _mark_logged(u, items)}


class UploadIn(BaseModel):
    ics: str
    start: Optional[str] = None
    end: Optional[str] = None


@api.post("/calendar/upload")
async def upload(body: UploadIn, u: TokenUser = Depends(core.current_user)):
    await advanced._require_worklog(u)
    if len(body.ics) > MAX_ICS:
        raise HTTPException(413, "Calendar too large")
    s, e = _range(body.start, body.end)
    items = await asyncio.to_thread(_parse, body.ics, s, e)
    return {"start": s.isoformat(), "end": e.isoformat(), "meetings": await _mark_logged(u, items)}


class LogItem(BaseModel):
    key: str
    title: str
    date: str
    minutes: float
    project_id: Optional[str] = None
    task_id: Optional[str] = None


class LogIn(BaseModel):
    items: List[LogItem]


@api.post("/calendar/log")
async def log_meetings(body: LogIn, u: TokenUser = Depends(core.current_user)):
    """Log the meetings the person ticked. Each becomes a time entry with id cal-<key>: re-logging is a no-op."""
    await advanced._require_worklog(u)
    if len(body.items) > 200:
        raise HTTPException(400, "Log at most 200 meetings at once")
    created, skipped, errors = 0, 0, []
    for it in body.items:
        if not it.key.isalnum() or len(it.key) != 24:
            errors.append({"key": it.key, "error": "bad key"})
            continue
        try:
            e = await advanced._create_manual_entry(u, advanced.ManualEntryIn(
                id=f"cal-{it.key}", date=it.date, minutes=it.minutes, note=f"Meeting: {it.title[:180]}",
                project_id=it.project_id, task_id=it.task_id), source="calendar")
        except HTTPException as ex:
            errors.append({"key": it.key, "error": ex.detail})
            continue
        if e.get("duplicate"):
            skipped += 1
        else:
            created += 1
    return {"created": created, "already_logged": skipped, "errors": errors}

