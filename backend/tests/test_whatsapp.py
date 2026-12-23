"""Roadmap 3.2: WhatsApp — verified webhook, code-based linking, shared chat commands, approvals from chat."""
import hashlib
import hmac
import json
import sys
from datetime import date

from conftest import H

SECRET = "wa-app-secret"


def _setup(company, monkeypatch):
    wa = sys.modules["whatsapp"]
    monkeypatch.setattr(wa, "WA_APP_SECRET", SECRET)
    monkeypatch.setattr(wa, "WA_VERIFY", "verify-me")
    sent = []
    monkeypatch.setattr(wa, "wa_send", lambda to, text: sent.append((to, text)) or True)
    n = {"i": 0}

    def say(frm, text, sig=None):
        n["i"] += 1
        body = json.dumps({"entry": [{"changes": [{"value": {"messages": [
            {"id": f"wamid.{n['i']}", "from": frm, "type": "text", "text": {"body": text}}]}}]}]}).encode()
        s = sig or "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        return company["c"].post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": s,
                                                                                  "Content-Type": "application/json"})
    return wa, sent, say


def test_verify_signature_and_dedupe(company, monkeypatch):
    c = company["c"]
    wa, sent, say = _setup(company, monkeypatch)
    ok = c.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    assert c.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}).status_code == 403
    assert say("911", "hi", sig="sha256=deadbeef").status_code == 401
    r = say("911", "hi")
    assert r.json()["handled"] == 1 and "isn't linked" in sent[-1][1]
    # Meta retries the same message id → handled once
    body = json.dumps({"entry": [{"changes": [{"value": {"messages": [{"id": "dup", "from": "911", "type": "text", "text": {"body": "x"}}]}}]}]}).encode()
    hdr = {"X-Hub-Signature-256": "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest(), "Content-Type": "application/json"}
    assert c.post("/api/whatsapp/webhook", content=body, headers=hdr).json()["handled"] == 1
    assert c.post("/api/whatsapp/webhook", content=body, headers=hdr).json()["handled"] == 0


def test_link_with_code_then_commands_and_approvals(company, monkeypatch):
    c = company["c"]
    wa, sent, say = _setup(company, monkeypatch)
    code = c.post("/api/whatsapp/link", headers=H(company["emp1"])).json()["code"]
    assert len(code) == 8
    say("919800000001", f"LINK {code}")
    assert "linked" in sent[-1][1]
    st = c.get("/api/whatsapp/status", headers=H(company["emp1"])).json()
    assert st["linked"] and st["number_ending"] == "0001"
    say("919800000001", "/log 90m client call")
    assert "Logged 90" in sent[-1][1]
    entries = c.get("/api/time/entries", headers=H(company["emp1"])).json()
    assert entries[0]["source"] == "whatsapp"
    say("919800000001", "/in field")
    assert "Checked in · Field" in sent[-1][1]
    say("919800000001", "/out")
    assert "Checked out" in sent[-1][1]
    c.post("/api/timesheets/submit", headers=H(company["emp1"]), json={})
    c.post("/api/leaves", headers=H(company["emp1"]), json={"start_date": f"{date.today().year + 1}-03-02",
                                                             "end_date": f"{date.today().year + 1}-03-03", "leave_type": "casual"})
    # supervisor links too and approves from chat
    code2 = c.post("/api/whatsapp/link", headers=H(company["sup1"])).json()["code"]
    say("919800000002", f"link {code2}")
    say("919800000002", "/requests")
    listing = sent[-1][1]
    codes = [w for w in listing.split() if len(w) == 6 and w[0] in "LT"]
    assert len(codes) == 2, listing
    for cd in codes:
        say("919800000002", f"/ok {cd}")
        assert "Approved" in sent[-1][1], sent[-1][1]
    assert c.get("/api/timesheets", headers=H(company["emp1"])).json()[0]["status"] == "approved"
    assert c.get("/api/leaves", headers=H(company["emp1"])).json()[0]["status"] == "approved"
    # sup2 isn't their approver: sees nothing
    code3 = c.post("/api/whatsapp/link", headers=H(company["sup2"])).json()["code"]
    say("919800000003", f"LINK {code3}")
    say("919800000003", "/requests")
    assert "Nothing waiting" in sent[-1][1]


def test_link_code_guessing_is_limited(company, monkeypatch):
    c = company["c"]
    wa, sent, say = _setup(company, monkeypatch)
    real = c.post("/api/whatsapp/link", headers=H(company["emp1"])).json()["code"]
    for i in range(5):
        say("910000000009", f"LINK {int(real) ^ (i + 1):08d}")
    say("910000000009", f"LINK {real}")  # even the right code is refused after 5 misses
    assert "Too many" in sent[-1][1]
    assert not c.get("/api/whatsapp/status", headers=H(company["emp1"])).json()["linked"]
