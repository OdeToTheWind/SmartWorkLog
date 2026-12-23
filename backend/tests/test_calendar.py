"""Roadmap 3.3: calendar meetings become work-log suggestions; logging is idempotent; only known hosts fetched."""
from datetime import date, timedelta

from conftest import H


def _ics():
    d = date.today() - timedelta(days=2)
    s = d.strftime("%Y%m%d")
    return f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:standup@example
DTSTART:{s}T043000Z
DTEND:{s}T044500Z
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Daily stand-up
END:VEVENT
BEGIN:VEVENT
UID:review@example
DTSTART:{s}T090000Z
DTEND:{s}T100000Z
SUMMARY:Client review
END:VEVENT
BEGIN:VEVENT
UID:holiday@example
DTSTART;VALUE=DATE:{s}
SUMMARY:Office closed
END:VEVENT
BEGIN:VEVENT
UID:gone@example
DTSTART:{s}T120000Z
DTEND:{s}T130000Z
STATUS:CANCELLED
SUMMARY:Cancelled thing
END:VEVENT
END:VCALENDAR
"""


def test_upload_suggest_and_log_once(company):
    c, e1 = company["c"], H(company["emp1"])
    r = c.post("/api/calendar/upload", headers=e1, json={"ics": _ics()}).json()
    titles = [m["title"] for m in r["meetings"]]
    assert titles.count("Daily stand-up") == 3 and "Client review" in titles  # recurring expanded
    assert "Office closed" not in titles and "Cancelled thing" not in titles
    pick = [m for m in r["meetings"] if m["title"] == "Client review"] + r["meetings"][:1]
    body = {"items": [{k: m[k] for k in ("key", "title", "date", "minutes")} for m in pick]}
    assert c.post("/api/calendar/log", headers=e1, json=body).json() == {"created": 2, "already_logged": 0, "errors": []}
    assert c.post("/api/calendar/log", headers=e1, json=body).json()["already_logged"] == 2
    again = c.post("/api/calendar/upload", headers=e1, json={"ics": _ics()}).json()["meetings"]
    assert sum(m["logged"] for m in again) == 2
    entries = c.get("/api/time/entries", headers=e1).json()
    assert {e["source"] for e in entries} == {"calendar"} and sum(e["minutes"] for e in entries) == 75
    assert c.post("/api/calendar/upload", headers=e1, json={"ics": "not a calendar"}).status_code == 400


def test_feed_url_must_be_a_known_https_calendar(company):
    c, e1 = company["c"], H(company["emp1"])
    for bad in ("http://calendar.google.com/x.ics", "https://169.254.169.254/latest", "https://evil.example/cal.ics",
                "https://calendar.google.com.evil.example/x.ics"):
        assert c.put("/api/calendar/feed", headers=e1, json={"url": bad}).status_code == 400, bad
    ok = c.put("/api/calendar/feed", headers=e1, json={"url": "https://calendar.google.com/calendar/ical/x%40gmail.com/private-abc/basic.ics"})
    assert ok.status_code == 200 and ok.json()["host"] == "calendar.google.com"
    st = c.get("/api/calendar/feed", headers=e1).json()
    assert st == {"connected": True, "host": "calendar.google.com"}  # the secret link itself is never returned
