"""Custom fields, report templates (roadmap 3.5) and the branding add-on (roadmap 3.6).

Custom fields (Business plan and up): HR defines extra fields for tasks, daily updates, time entries or people —
text, number, date, yes/no or a pick-list. Values live on the record under `custom`.

Report templates:
  • daily-update templates — the questions people answer in their daily update (company default, or per team);
  • export templates — which columns (including custom fields) a CSV export of time entries or tasks has.

Branding (Enterprise, or the add-on on a paid plan): workspace name, colour, logo (PNG / JPEG / WebP, ≤ 200 KB),
sender name for report emails, and a subdomain of BRAND_ROOT_DOMAIN or the customer's own domain. The login page
asks GET /api/public/branding?host=… before anyone signs in; reports and Make.com payloads carry the branding.
"""
import base64
import csv
import io
import os
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel

import advanced
import server as core
from plans import has_feature
from worklog import policies

api = core.api
TokenUser = core.TokenUser
HR = ("super_admin", "hr")
ENTITIES = {"task": "tasks", "daily_update": "daily_updates", "time_entry": "time_entries", "person": "users"}
TYPES = ("text", "number", "date", "checkbox", "select")
MAX_FIELDS = 30
_KEY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_SUB = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9-]+\.)+[a-z]{2,}$")
RESERVED_SUBS = {"www", "app", "api", "admin", "mail", "status", "docs", "help", "demo", "static"}
LOGO_MAX = 200_000
LOGO_MAGIC = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


async def _need(u: TokenUser, feature: str, label: str):
    if not has_feature(await core.get_company(u.company_id), feature):
        raise HTTPException(402, f"{label} isn't included in your plan")


# =====================================================================================
# CUSTOM FIELDS
# =====================================================================================
class FieldIn(BaseModel):
    entity: str
    key: str
    label: str
    type: str = "text"
    options: List[str] = []
    required: bool = False
    active: bool = True


@api.get("/custom-fields")
async def list_fields(entity: Optional[str] = None, u: TokenUser = Depends(core.current_user)):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if entity:
        q["entity"] = entity
    if u.role not in HR:
        q["active"] = True
    return await db.custom_fields.find(q, {"_id": 0}).sort([("entity", 1), ("order", 1)]).to_list(500)


@api.post("/custom-fields")
async def save_field(body: FieldIn, u: TokenUser = Depends(core.require_roles(*HR))):
    """Create or update (by entity + key) a custom field."""
    await _need(u, "custom_fields", "Custom fields")
    if body.entity not in ENTITIES:
        raise HTTPException(400, f"entity must be one of {list(ENTITIES)}")
    if not _KEY.match(body.key):
        raise HTTPException(400, "key must be 2-40 lowercase letters, digits or _ and start with a letter")
    if body.type not in TYPES:
        raise HTTPException(400, f"type must be one of {TYPES}")
    if not 1 <= len(body.label.strip()) <= 60:
        raise HTTPException(400, "label must be 1-60 characters")
    opts = list(dict.fromkeys(o.strip()[:60] for o in body.options if o.strip()))
    if body.type == "select" and not 2 <= len(opts) <= 50:
        raise HTTPException(400, "A pick-list needs 2-50 options")
    q = {"company_id": u.company_id, "entity": body.entity, "key": body.key}
    existing = await db.custom_fields.find_one(q, {"_id": 0})
    if not existing and await db.custom_fields.count_documents({"company_id": u.company_id, "entity": body.entity}) >= MAX_FIELDS:
        raise HTTPException(400, f"At most {MAX_FIELDS} custom fields per record type")
    if existing and existing["type"] != body.type:
        raise HTTPException(409, "A field's type can't change once created — add a new field instead")
    doc = {**q, "label": body.label.strip(), "type": body.type, "options": opts if body.type == "select" else [],
           "required": body.required, "active": body.active, "updated_at": core.now_iso()}
    await db.custom_fields.update_one(q, {"$set": doc, "$setOnInsert": {
        "id": core.gen_id(), "order": await db.custom_fields.count_documents({"company_id": u.company_id, "entity": body.entity})}},
        upsert=True)
    await core.audit(u.company_id, "custom_field_saved", u.user_id, None, None, existing, doc)
    return await db.custom_fields.find_one(q, {"_id": 0})


def _coerce(f: dict, v: Any) -> Any:
    if v is None or v == "":
        if f["required"]:
            raise HTTPException(400, f"{f['label']} is required")
        return None
    try:
        if f["type"] == "number":
            return float(v)
        if f["type"] == "checkbox":
            if not isinstance(v, bool):
                raise ValueError
            return v
        if f["type"] == "date":
            return date.fromisoformat(str(v)[:10]).isoformat()
        if f["type"] == "select":
            if v not in f["options"]:
                raise ValueError
            return v
        return str(v)[:2000]
    except (ValueError, TypeError):
        raise HTTPException(400, f"{f['label']}: invalid value")


async def validate(company_id: str, entity: str, values: Dict[str, Any], partial: bool = True) -> Dict[str, Any]:
    fields = {f["key"]: f for f in await db.custom_fields.find({"company_id": company_id, "entity": entity, "active": True},
                                                               {"_id": 0}).to_list(MAX_FIELDS)}
    unknown = set(values) - set(fields)
    if unknown:
        raise HTTPException(400, f"Unknown fields: {sorted(unknown)}")
    out = {k: _coerce(fields[k], v) for k, v in values.items()}
    if not partial:
        for k, f in fields.items():
            if f["required"] and out.get(k) is None:
                raise HTTPException(400, f"{f['label']} is required")
    return out


class ValuesIn(BaseModel):
    values: Dict[str, Any]


async def _may_edit(u: TokenUser, entity: str, rec: dict) -> bool:
    if entity == "person":
        return u.role in HR
    owner = rec.get("assigned_to_user_id") if entity == "task" else rec.get("user_id")
    if entity == "task":
        return await core.can_view_task(u, rec) and (owner == u.user_id or rec.get("created_by_user_id") == u.user_id
                                                     or u.role in ("supervisor", *HR))
    if entity == "time_entry" and rec.get("locked"):
        return False
    return owner == u.user_id or (u.role in HR) or owner in await policies.approvee_ids(u)


@api.put("/custom-values/{entity}/{rid}")
async def set_values(entity: str, rid: str, body: ValuesIn, u: TokenUser = Depends(core.current_user)):
    await _need(u, "custom_fields", "Custom fields")
    if entity not in ENTITIES:
        raise HTTPException(404, "Unknown record type")
    coll = getattr(db, ENTITIES[entity])
    rec = await coll.find_one({"id": rid, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not rec or not await _may_edit(u, entity, rec):
        raise HTTPException(404, "Not found")
    clean = await validate(u.company_id, entity, body.values)
    merged = {**(rec.get("custom") or {}), **clean}
    merged = {k: v for k, v in merged.items() if v is not None}
    await coll.update_one({"id": rid}, {"$set": {"custom": merged}})
    return {"custom": merged}


# =====================================================================================
# REPORT TEMPLATES
# =====================================================================================
class Question(BaseModel):
    key: str
    label: str
    required: bool = False
    hint: Optional[str] = None


class UpdateTemplateIn(BaseModel):
    name: str
    questions: List[Question]
    team_ids: List[str] = []   # empty = company default


@api.get("/report-templates")
async def list_templates(u: TokenUser = Depends(core.require_roles(*HR))):
    return await db.report_templates.find({"company_id": u.company_id}, {"_id": 0}).sort("name", 1).to_list(200)


def _check_template_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "Template name must be 1-60 characters")
    return name


@api.post("/report-templates/daily-update")
async def save_update_template(body: UpdateTemplateIn, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u, "custom_fields", "Report templates")
    name = _check_template_name(body.name)
    if not 1 <= len(body.questions) <= 10:
        raise HTTPException(400, "A template has 1-10 questions")
    keys = [q.key for q in body.questions]
    if len(set(keys)) != len(keys) or not all(_KEY.match(k) for k in keys):
        raise HTTPException(400, "Question keys must be unique, lowercase, start with a letter")
    teams = {t["id"] for t in await db.teams.find({"company_id": u.company_id}, {"_id": 0, "id": 1}).to_list(1000)}
    if set(body.team_ids) - teams:
        raise HTTPException(400, "Unknown team")
    # a team can have one template; the company one default
    clash = {"company_id": u.company_id, "kind": "daily_update", "name": {"$ne": name}}
    if body.team_ids:
        clash["team_ids"] = {"$in": body.team_ids}
    else:
        clash["team_ids"] = []
    if await db.report_templates.find_one(clash, {"_id": 1}):
        raise HTTPException(409, "Another template already covers that team (or is the company default)")
    doc = {"company_id": u.company_id, "kind": "daily_update", "name": name, "team_ids": body.team_ids,
           "questions": [{"key": q.key, "label": q.label.strip()[:200], "required": q.required, "hint": (q.hint or "")[:200] or None}
                         for q in body.questions], "updated_at": core.now_iso()}
    q = {"company_id": u.company_id, "kind": "daily_update", "name": name}
    await db.report_templates.update_one(q, {"$set": doc, "$setOnInsert": {"id": core.gen_id()}}, upsert=True)
    return await db.report_templates.find_one(q, {"_id": 0})


@api.delete("/report-templates/{tid}")
async def delete_template(tid: str, u: TokenUser = Depends(core.require_roles(*HR))):
    res = await db.report_templates.delete_one({"id": tid, "company_id": u.company_id})
    if not res.deleted_count:
        raise HTTPException(404, "Template not found")
    return {"ok": True}


@api.get("/report-templates/mine")
async def my_template(u: TokenUser = Depends(core.current_user)):
    """The daily-update questions for this person: their team's template, else the company default, else none."""
    if not has_feature(await core.get_company(u.company_id), "custom_fields"):
        return {"template": None}
    me = await db.users.find_one({"id": u.user_id}, {"_id": 0, "team_id": 1})
    t = None
    if (me or {}).get("team_id"):
        t = await db.report_templates.find_one({"company_id": u.company_id, "kind": "daily_update", "team_ids": me["team_id"]}, {"_id": 0})
    t = t or await db.report_templates.find_one({"company_id": u.company_id, "kind": "daily_update", "team_ids": []}, {"_id": 0})
    return {"template": t}


# --- export templates ---
BASE_COLUMNS = {
    "time_entries": ["date", "person", "client", "project", "task", "billable", "minutes", "hours", "source", "note"],
    "tasks": ["title", "assignee", "status", "priority", "deadline", "project", "created_at", "updated_at"],
}
_CUSTOM_ENTITY = {"time_entries": "time_entry", "tasks": "task"}


class ExportTemplateIn(BaseModel):
    name: str
    entity: str
    columns: List[str]


@api.get("/export-templates/columns")
async def export_columns(entity: str, u: TokenUser = Depends(core.require_roles(*HR, "supervisor"))):
    if entity not in BASE_COLUMNS:
        raise HTTPException(400, f"entity must be one of {list(BASE_COLUMNS)}")
    fields = await db.custom_fields.find({"company_id": u.company_id, "entity": _CUSTOM_ENTITY[entity], "active": True},
                                         {"_id": 0, "key": 1, "label": 1}).to_list(MAX_FIELDS)
    return {"base": BASE_COLUMNS[entity], "custom": [{"column": f"custom.{f['key']}", "label": f["label"]} for f in fields]}


@api.post("/export-templates")
async def save_export_template(body: ExportTemplateIn, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u, "custom_fields", "Report templates")
    name = _check_template_name(body.name)
    cols = await export_columns(body.entity, u)
    allowed = set(cols["base"]) | {c["column"] for c in cols["custom"]}
    if not body.columns or set(body.columns) - allowed:
        raise HTTPException(400, f"Columns must come from: {sorted(allowed)}")
    q = {"company_id": u.company_id, "kind": "export", "name": name}
    await db.report_templates.update_one(q, {"$set": {**q, "entity": body.entity, "columns": body.columns,
                                                      "updated_at": core.now_iso()},
                                             "$setOnInsert": {"id": core.gen_id(), "team_ids": []}}, upsert=True)
    return await db.report_templates.find_one(q, {"_id": 0})


@api.get("/export-templates/{tid}.csv")
async def run_export(tid: str, start: Optional[str] = None, end: Optional[str] = None,
                     u: TokenUser = Depends(core.require_roles(*HR, "supervisor"))):
    t = await db.report_templates.find_one({"id": tid, "company_id": u.company_id, "kind": "export"}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Template not found")
    e = advanced._parse_day(end, "end") if end else core.today_utc()
    s = advanced._parse_day(start, "start") if start else e - timedelta(days=30)
    scope = None if u.role in HR else await policies.approvee_ids(u) + [u.user_id]
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    if t["entity"] == "time_entries":
        q: Dict[str, Any] = {"company_id": u.company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}
        if scope is not None:
            q["user_id"] = {"$in": scope}
        rows = await db.time_entries.find(q, {"_id": 0}).sort("date", 1).to_list(200000)
        base = lambda r: {"date": r["date"], "person": names.get(r["user_id"], ""), "client": r.get("client_name"),
                          "project": r.get("project_name"), "task": r.get("task_title"), "billable": "yes" if r.get("billable") else "no",
                          "minutes": r.get("minutes"), "hours": round((r.get("minutes") or 0) / 60, 2), "source": r.get("source"),
                          "note": r.get("note")}
    else:
        q = {"company_id": u.company_id, "archived": {"$ne": True},
             "updated_at": {"$gte": s.isoformat(), "$lte": (e + timedelta(days=1)).isoformat()}}
        if scope is not None:
            q["assigned_to_user_id"] = {"$in": scope}
        rows = await db.tasks.find(q, {"_id": 0}).sort("updated_at", 1).to_list(200000)
        base = lambda r: {"title": r.get("title"), "assignee": names.get(r.get("assigned_to_user_id"), ""), "status": r.get("status"),
                          "priority": r.get("priority"), "deadline": r.get("deadline"), "project": r.get("project_name"),
                          "created_at": r.get("created_at"), "updated_at": r.get("updated_at")}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(t["columns"])
    for r in rows:
        b = base(r)
        w.writerow([advanced._csv_safe(str((r.get("custom") or {}).get(c[7:], "") if c.startswith("custom.") else (b.get(c) if b.get(c) is not None else "")))
                    for c in t["columns"]])
    slug = re.sub(r"[^a-z0-9]+", "-", t["name"].lower()).strip("-") or "export"
    return advanced._csv_response(buf.getvalue(), f"{slug}_{s.isoformat()}_{e.isoformat()}.csv")


# =====================================================================================
# BRANDING
# =====================================================================================
class BrandingIn(BaseModel):
    app_name: Optional[str] = None
    primary_color: Optional[str] = None
    email_from_name: Optional[str] = None
    subdomain: Optional[str] = None
    custom_domain: Optional[str] = None


@api.get("/branding")
async def get_branding(u: TokenUser = Depends(core.current_user)):
    c = await core.get_company(u.company_id)
    b = dict((c or {}).get("branding") or {})
    logo = b.pop("logo", None)
    return {**b, "has_logo": bool(logo), "enabled": has_feature(c, "branding"), "brand": await core.brand_of(u.company_id),
            "root_domain": os.environ.get("BRAND_ROOT_DOMAIN", "")}


@api.put("/branding")
async def set_branding(body: BrandingIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    await _need(u, "branding", "Branding (add-on)")
    c = await core.get_company(u.company_id)
    b = dict((c or {}).get("branding") or {})
    if body.app_name is not None:
        b["app_name"] = body.app_name.strip()[:40] or None
    if body.email_from_name is not None:
        b["email_from_name"] = body.email_from_name.strip()[:60] or None
    if body.primary_color is not None:
        if body.primary_color and not _HEX.match(body.primary_color):
            raise HTTPException(400, "Colour must look like #4F46E5")
        b["primary_color"] = body.primary_color or None
    for key, rx, what in (("subdomain", _SUB, "Subdomain: 3-32 lowercase letters, digits or -"),
                          ("custom_domain", _DOMAIN, "Give a domain like work.acme.com")):
        v = getattr(body, key)
        if v is None:
            continue
        v = v.strip().lower()
        if v:
            if not rx.match(v) or (key == "subdomain" and v in RESERVED_SUBS):
                raise HTTPException(400, what)
            if await db.companies.find_one({"id": {"$ne": u.company_id}, f"branding.{key}": v}, {"_id": 1}):
                raise HTTPException(409, f"That {key.replace('_', ' ')} is taken")
        b[key] = v or None
    await db.companies.update_one({"id": u.company_id}, {"$set": {"branding": b}})
    await core.audit(u.company_id, "branding_changed", u.user_id, None, None, None,
                     {k: v for k, v in b.items() if k != "logo"})
    return await get_branding(u)


class LogoIn(BaseModel):
    data_base64: str


def _sniff(data: bytes) -> str:
    for magic, ctype in LOGO_MAGIC.items():
        if data.startswith(magic):
            return ctype
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise HTTPException(400, "Logo must be a PNG, JPEG or WebP image (SVG isn't accepted)")


@api.put("/branding/logo")
async def set_logo(body: LogoIn, u: TokenUser = Depends(core.require_roles("super_admin"))):
    await _need(u, "branding", "Branding (add-on)")
    raw = body.data_base64.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(400, "Couldn't read the image")
    if len(data) > LOGO_MAX:
        raise HTTPException(413, "Logo must be 200 KB or smaller")
    ctype = _sniff(data)
    c = await core.get_company(u.company_id)
    version = int((((c or {}).get("branding") or {}).get("logo") or {}).get("version", 0)) + 1
    await db.companies.update_one({"id": u.company_id}, {"$set": {"branding.logo": {
        "content_type": ctype, "data": base64.b64encode(data).decode(), "version": version}}})
    return {"ok": True, "version": version}


@api.delete("/branding/logo")
async def delete_logo(u: TokenUser = Depends(core.require_roles("super_admin"))):
    await db.companies.update_one({"id": u.company_id}, {"$unset": {"branding.logo": ""}})
    return {"ok": True}


@api.get("/public/branding/{company_id}/logo")
async def public_logo(company_id: str):
    c = await db.companies.find_one({"id": company_id}, {"_id": 0})
    logo = ((c or {}).get("branding") or {}).get("logo")
    if not logo or not has_feature(c, "branding"):
        raise HTTPException(404, "No logo")
    return Response(base64.b64decode(logo["data"]), media_type=logo["content_type"],
                    headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'"})


@api.get("/public/branding")
async def public_branding(host: str):
    """For the sign-in page: the branding of the workspace this host belongs to (nothing else is revealed)."""
    host = host.strip().lower().split(":")[0]
    root = os.environ.get("BRAND_ROOT_DOMAIN", "").strip().lower()
    q = None
    if root and host.endswith("." + root):
        q = {"branding.subdomain": host[: -len(root) - 1]}
    elif host and _DOMAIN.match(host):
        q = {"branding.custom_domain": host}
    c = await db.companies.find_one(q, {"_id": 0}) if q else None
    if not c or not has_feature(c, "branding"):
        return {"branded": False}
    b = await core.brand_of(c["id"])
    return {"branded": True, "name": b["name"], "primary_color": b["primary_color"],
            "logo_url": f"/api/public/branding/{c['id']}/logo?v={c['branding']['logo']['version']}" if (c.get("branding") or {}).get("logo") else None}


async def _ensure_indexes():
    await db.custom_fields.create_index([("company_id", 1), ("entity", 1), ("key", 1)], unique=True)
    await db.report_templates.create_index([("company_id", 1), ("kind", 1), ("name", 1)], unique=True)
    for key in ("branding.subdomain", "branding.custom_domain"):  # unique when set; many companies have none
        await db.companies.create_index(key, unique=True, partialFilterExpression={key: {"$type": "string"}})


core.STARTUP_HOOKS.append(_ensure_indexes)
