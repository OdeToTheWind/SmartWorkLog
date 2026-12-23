"""Payroll export (roadmap 4.4) — monthly attendance and pay inputs for Tally, Keka, greytHR or a plain CSV.

Per person and month: calendar days, weekly offs, holidays, working days, days present (from check-ins), leave taken
by type (paid / unpaid), absent days, loss-of-pay (LOP) days, paid days, overtime hours (check-in time beyond the
workday), hours logged and billable, published shifts and night shifts, and approved perk reimbursements.

When a company doesn't use check-in at all, presence is *assumed* on working days not on leave — the export says so.

HR finalises a month: the numbers are frozen as a payroll run, so later edits can't silently change what was paid.
The run shows how many people's numbers have changed since, and HR can reopen it.

Vendor formats follow each product's standard attendance / LOP import. Column names in those products can be
customised per account — check against your own import template before the first payroll (docs/PAYROLL.md).
"""
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel

import advanced
import leave_policies
import perks
import server as core
import shifts
from plans import has_feature
from worklog import policies

api = core.api
TokenUser = core.TokenUser
HR = ("super_admin", "hr")
FORMATS = ("csv", "keka", "greythr", "tally")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


async def _need(u: TokenUser):
    if not has_feature(await core.get_company(u.company_id), "payroll_export"):
        raise HTTPException(402, "Payroll export isn't included in your plan")


def _bounds(month: str):
    try:
        s = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(400, "month must look like 2026-04")
    e = (s.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return s, e


# ---------- employee codes ----------
class CodesIn(BaseModel):
    csv: Optional[str] = None                 # "email,employee_code" rows
    codes: Dict[str, str] = {}                # {user_id: code}


@api.put("/payroll/codes")
async def set_codes(body: CodesIn, u: TokenUser = Depends(core.require_roles(*HR))):
    users = {x["id"]: x for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "email": 1}).to_list(100000)}
    by_email = {x["email"].lower(): x["id"] for x in users.values() if x.get("email")}
    pairs = dict(body.codes)
    errors = []
    if body.csv:
        for i, row in enumerate(csv.DictReader(io.StringIO(body.csv.strip())), start=2):
            email, code = (row.get("email") or "").strip().lower(), (row.get("employee_code") or "").strip()
            if email not in by_email:
                errors.append({"row": i, "error": f"No person with email {email or '(blank)'}"})
            else:
                pairs[by_email[email]] = code
    for uid, code in pairs.items():
        if uid not in users:
            errors.append({"user_id": uid, "error": "Unknown person"})
            continue
        if len(code) > 30:
            errors.append({"user_id": uid, "error": "Code is longer than 30 characters"})
            continue
        if code and await db.users.find_one({"company_id": u.company_id, "employee_code": code, "id": {"$ne": uid}}, {"_id": 1}):
            errors.append({"user_id": uid, "error": f"Code {code} is already used"})
            continue
        await db.users.update_one({"id": uid}, {"$set": {"employee_code": code or None}})
    return {"updated": len(pairs) - len([e for e in errors if "user_id" in e]), "errors": errors}


# ---------- settings ----------
class SettingsIn(BaseModel):
    overtime: bool = True                       # count check-in time beyond the workday
    absent_is_lop: bool = True                  # working days with no check-in and no leave are loss of pay
    tally_attendance_types: Dict[str, str] = {"present": "Present", "absent": "Absent", "overtime": "Overtime"}


@api.get("/payroll/settings")
async def get_settings(u: TokenUser = Depends(core.require_roles(*HR))):
    c = await core.get_company(u.company_id)
    return {**SettingsIn().model_dump(), **((c or {}).get("payroll") or {})}


@api.put("/payroll/settings")
async def put_settings(body: SettingsIn, u: TokenUser = Depends(core.require_roles(*HR))):
    if set(body.tally_attendance_types) != {"present", "absent", "overtime"} or \
            not all(0 < len(v.strip()) <= 60 for v in body.tally_attendance_types.values()):
        raise HTTPException(400, "Give Tally names for present, absent and overtime")
    await db.companies.update_one({"id": u.company_id}, {"$set": {"payroll": body.model_dump()}})
    return body.model_dump()


# ---------- the numbers ----------
async def compute(company_id: str, month: str) -> List[Dict[str, Any]]:
    s, e = _bounds(month)
    c = await core.get_company(company_id)
    cfg = {**SettingsIn().model_dump(), **((c or {}).get("payroll") or {})}
    users = await db.users.find({"company_id": company_id, "$or": [{"active": True}, {"deactivated_at": {"$gte": s.isoformat()}}]},
                                {"_id": 0, "password_hash": 0}).sort("name", 1).to_list(100000)
    uses_checkin = bool(await db.attendance.find_one({"company_id": company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}},
                                                     {"_id": 1}))
    types = await db.leave_types.find({"company_id": company_id}, {"_id": 0}).to_list(200)
    refunds = await perks.reimbursements(company_id, month)
    rows = []
    for usr in users:
        joined = (usr.get("created_at") or s.isoformat())[:10]
        if joined > e.isoformat():
            continue  # not with the company yet that month
        pol = await policies.effective(usr)
        workday_min = float(pol.get("workday_hours", 8)) * 60
        off = set(pol.get("weekly_off") or [])
        region = pol.get("holiday_region") or "all"
        holidays = {h["date"] for h in await db.holidays.find(
            {"company_id": company_id, "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}, "applies_to": {"$in": ["all", region]}},
            {"_id": 0, "date": 1}).to_list(500)}
        days = [s + timedelta(days=i) for i in range((e - s).days + 1)]
        working = [d for d in days if leave_policies._DOW[d.weekday()] not in off and d.isoformat() not in holidays]
        weekly_off = sum(1 for d in days if leave_policies._DOW[d.weekday()] in off)
        # leave inside the month, per type
        leave_by_type: Dict[str, float] = {}
        leave_dates = set()
        async for lv in db.leaves.find({"company_id": company_id, "user_id": usr["id"], "status": "approved",
                                        "start_date": {"$lte": e.isoformat()}, "end_date": {"$gte": s.isoformat()}}, {"_id": 0}):
            d = max(s, date.fromisoformat(lv["start_date"][:10]))
            last = min(e, date.fromisoformat(lv["end_date"][:10]))
            t = leave_policies._type_for(types, lv.get("leave_type")) or {"name": lv.get("leave_type") or "leave", "paid": True}
            while d <= last:
                if d in working and d.isoformat() not in leave_dates:
                    leave_dates.add(d.isoformat())
                    key = f"{t['name']}{'' if t.get('paid', True) else ' (unpaid)'}"
                    leave_by_type[key] = leave_by_type.get(key, 0) + 1
                d += timedelta(days=1)
        unpaid = sum(v for k, v in leave_by_type.items() if k.endswith("(unpaid)"))
        paid_leave = sum(leave_by_type.values()) - unpaid
        # presence + overtime
        att: Dict[str, int] = {}
        async for a in db.attendance.find({"company_id": company_id, "user_id": usr["id"],
                                           "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}}, {"_id": 0, "date": 1, "minutes": 1}):
            att[a["date"]] = att.get(a["date"], 0) + int(a.get("minutes") or 0)
        before_joining = [d for d in working if d.isoformat() < joined]
        if uses_checkin:
            present = sum(1 for d in working if d.isoformat() in att and d.isoformat() not in leave_dates)
            absent = len(working) - present - len(leave_dates) - len(before_joining)
            absent = max(0, absent)
            source = "check-in"
        else:
            present = len(working) - len(leave_dates) - len(before_joining)
            absent = 0
            source = "assumed"
        overtime = sum(max(0, m - workday_min) for m in att.values()) / 60 if cfg["overtime"] else 0
        lop = unpaid + (absent if cfg["absent_is_lop"] else 0)
        employed_days = sum(1 for d in days if d.isoformat() >= joined)  # part-month joiners are paid from day one
        te = await db.time_entries.find({"company_id": company_id, "user_id": usr["id"], "date": {"$gte": s.isoformat(), "$lte": e.isoformat()}},
                                        {"_id": 0, "minutes": 1, "billable": 1}).to_list(20000)
        rows.append({
            "user_id": usr["id"], "employee_code": usr.get("employee_code"), "name": usr["name"], "email": usr.get("email"),
            "role": usr["role"], "calendar_days": len(days), "weekly_off_days": weekly_off,
            "holidays": sum(1 for d in days if d.isoformat() in holidays and leave_policies._DOW[d.weekday()] not in off),
            "working_days": len(working), "present_days": max(0, present), "paid_leave_days": paid_leave, "unpaid_leave_days": unpaid,
            "absent_days": absent, "not_yet_joined_days": len(before_joining), "lop_days": lop, "paid_days": employed_days - lop,
            "leave_by_type": leave_by_type, "overtime_hours": round(overtime, 2), "attendance_source": source,
            "logged_hours": round(sum(x.get("minutes") or 0 for x in te) / 60, 2),
            "billable_hours": round(sum(x.get("minutes") or 0 for x in te if x.get("billable")) / 60, 2),
            **(await shifts.summary(company_id, usr["id"], s, e)),
            "reimbursements": refunds.get(usr["id"], {}),
        })
    return rows


def _fingerprint(row: dict) -> str:
    return hashlib.sha1(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()


@api.get("/payroll/{month}")
async def preview(month: str, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    live = await compute(u.company_id, month)
    run = await db.payroll_runs.find_one({"company_id": u.company_id, "month": month, "status": "final"}, {"_id": 0})
    changed = []
    if run:
        before = {r["user_id"]: _fingerprint(r) for r in run["rows"]}
        changed = [r["name"] for r in live if before.get(r["user_id"]) != _fingerprint(r)]
    return {"month": month, "rows": run["rows"] if run else live, "final": bool(run), "finalised_at": run and run["finalised_at"],
            "changed_since_final": changed, "missing_codes": [r["name"] for r in live if not r["employee_code"]]}


@api.post("/payroll/{month}/finalise")
async def finalise(month: str, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    if await db.payroll_runs.find_one({"company_id": u.company_id, "month": month, "status": "final"}, {"_id": 1}):
        raise HTTPException(409, "This month is already final — reopen it first")
    if _bounds(month)[1] >= core.today_utc() + timedelta(days=7):
        raise HTTPException(400, "A month can be finalised from a week before its end")
    rows = await compute(u.company_id, month)
    await db.payroll_runs.update_one({"company_id": u.company_id, "month": month},
                                     {"$set": {"company_id": u.company_id, "month": month, "status": "final", "rows": rows,
                                               "finalised_at": core.now_iso(), "finalised_by": u.user_id}}, upsert=True)
    await core.audit(u.company_id, "payroll_finalised", u.user_id, None, None, None, {"month": month, "people": len(rows)})
    return {"ok": True, "people": len(rows)}


@api.post("/payroll/{month}/reopen")
async def reopen(month: str, u: TokenUser = Depends(core.require_roles("super_admin"))):
    res = await db.payroll_runs.update_one({"company_id": u.company_id, "month": month, "status": "final"},
                                           {"$set": {"status": "reopened", "reopened_by": u.user_id, "reopened_at": core.now_iso()}})
    if not res.modified_count:
        raise HTTPException(404, "No final run for that month")
    await core.audit(u.company_id, "payroll_reopened", u.user_id, None, None, None, {"month": month})
    return {"ok": True}


# ---------- exports ----------
def _generic(rows: List[dict]) -> str:
    leave_cols = sorted({k for r in rows for k in r["leave_by_type"]})
    cur = sorted({k for r in rows for k in r["reimbursements"]})
    head = ["employee_code", "name", "email", "calendar_days", "weekly_off_days", "holidays", "working_days", "present_days",
            "paid_leave_days", "unpaid_leave_days", "absent_days", "lop_days", "paid_days", "overtime_hours", "logged_hours",
            "billable_hours", "shifts", "night_shifts", "attendance_source"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head + [f"leave: {k}" for k in leave_cols] + [f"reimbursement {c}" for c in cur])
    for r in rows:
        w.writerow([advanced._csv_safe(str(r.get(h) if r.get(h) is not None else "")) for h in head] +
                   [r["leave_by_type"].get(k, 0) for k in leave_cols] + [r["reimbursements"].get(c, 0) for c in cur])
    return buf.getvalue()


def _keka(rows: List[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Employee Number", "Employee Name", "Total Days", "Present Days", "Paid Leave", "LOP Days", "Overtime Hours"])
    for r in rows:
        w.writerow([r["employee_code"], advanced._csv_safe(r["name"]), r["calendar_days"], r["present_days"], r["paid_leave_days"],
                    r["lop_days"], r["overtime_hours"]])
    return buf.getvalue()


def _greythr(rows: List[dict], month: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Employee No", "Employee Name", "Month", "LOP Days", "Present Days", "Overtime Hours"])
    for r in rows:
        w.writerow([r["employee_code"], advanced._csv_safe(r["name"]), month, r["lop_days"], r["present_days"], r["overtime_hours"]])
    return buf.getvalue()


def _tally(rows: List[dict], month: str, company_name: str, names: Dict[str, str]) -> str:
    """Tally Prime: one Attendance voucher dated the last day of the month, one entry per person and type."""
    last = _bounds(month)[1].strftime("%Y%m%d")
    entries = []
    for r in rows:
        for kind, value in (("present", r["present_days"] + r["paid_leave_days"]), ("absent", r["lop_days"]), ("overtime", r["overtime_hours"])):
            if value:
                entries.append(f"""      <ATTENDANCEENTRIES.LIST>
       <NAME>{escape(r['name'])}</NAME>
       <ATTENDANCETYPE>{escape(names[kind])}</ATTENDANCETYPE>
       <ATTDTYPEVALUE>{value}</ATTDTYPEVALUE>
      </ATTENDANCEENTRIES.LIST>""")
    return f"""<ENVELOPE>
 <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
 <BODY><IMPORTDATA>
  <REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME><STATICVARIABLES><SVCURRENTCOMPANY>{escape(company_name)}</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>
  <REQUESTDATA>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <VOUCHER VCHTYPE="Attendance" ACTION="Create">
     <DATE>{last}</DATE>
     <VOUCHERTYPENAME>Attendance</VOUCHERTYPENAME>
     <NARRATION>{escape(f'Attendance for {month} from Smart WorkLog')}</NARRATION>
{chr(10).join(entries)}
    </VOUCHER>
   </TALLYMESSAGE>
  </REQUESTDATA>
 </IMPORTDATA></BODY>
</ENVELOPE>
"""


@api.get("/payroll/{month}/export")
async def export(month: str, fmt: str = "csv", company_name: Optional[str] = None, u: TokenUser = Depends(core.require_roles(*HR))):
    """`fmt`: csv | keka | greythr | tally. Uses the finalised run when there is one."""
    await _need(u)
    if fmt not in FORMATS:
        raise HTTPException(400, f"fmt must be one of {FORMATS}")
    data = await preview(month, u)
    rows = data["rows"]
    if fmt in ("keka", "greythr") and data["missing_codes"]:
        raise HTTPException(400, f"Add employee codes first (Payroll → Employee codes): {', '.join(data['missing_codes'][:10])}")
    await core.audit(u.company_id, "payroll_exported", u.user_id, None, None, None, {"month": month, "format": fmt, "final": data["final"]})
    tag = "" if data["final"] else "_DRAFT"
    if fmt == "tally":
        cfg = await get_settings(u)
        c = await core.get_company(u.company_id)
        xml = _tally(rows, month, (company_name or c["name"])[:100], cfg["tally_attendance_types"])
        return Response(xml, media_type="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="tally_attendance_{month}{tag}.xml"'})
    body = _keka(rows) if fmt == "keka" else _greythr(rows, month) if fmt == "greythr" else _generic(rows)
    return advanced._csv_response(body, f"payroll_{fmt}_{month}{tag}.csv")
