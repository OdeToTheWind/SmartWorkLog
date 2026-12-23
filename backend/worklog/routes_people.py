"""Users, teams, bulk import."""
from fastapi import Depends, HTTPException
from pydantic import BaseModel, EmailStr
from typing import List, Optional, Dict, Any
from plans import PLANS, plan_of, has_feature
from worklog.database import db
from worklog.common import CreateTeamIn, CreateUserIn, MIN_PASSWORD_LEN, ROLES, TokenUser, api, audit, check_password_strength, current_user, email_query, enforce_seat_limit, gen_id, get_company, hash_password, norm_email, now_iso, require_roles, validate_org_refs

# ---------- ROUTES: USERS / TEAMS ----------
class UserProfileIn(BaseModel):
    name: Optional[str] = None
    timezone: Optional[str] = None
    language: Optional[str] = None
    notification_prefs: Optional[Dict[str, Any]] = None
    # Telegram identity is set only through POST /telegram/link (which enforces uniqueness).

@api.patch("/users/me")
async def update_my_profile(body: UserProfileIn, u: TokenUser = Depends(current_user)):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        return {"ok": True}
    await db.users.update_one({"id": u.user_id}, {"$set": updates})
    return {"ok": True, "updated": updates}

class AdminUserPatch(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    team_id: Optional[str] = None  # "" to clear
    supervisor_id: Optional[str] = None  # "" to clear
    timezone: Optional[str] = None
    language: Optional[str] = None
    telegram_username: Optional[str] = None
    active: Optional[bool] = None

@api.patch("/users/{user_id}")
async def admin_update_user(user_id: str, body: AdminUserPatch, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    target = await db.users.find_one({"id": user_id, "company_id": u.company_id}, {"_id": 0, "password_hash": 0})
    if not target:
        raise HTTPException(404, "User not found")
    if u.role == "hr" and target.get("role") == "super_admin":
        raise HTTPException(403, "HR cannot modify super_admin")
    updates: Dict[str, Any] = {}
    raw = body.model_dump()
    for k, v in raw.items():
        if v is None: continue
        if k in ("team_id", "supervisor_id") and v == "":
            updates[k] = None
        elif k == "role" and v not in ROLES:
            raise HTTPException(400, f"Invalid role {v}")
        else:
            updates[k] = v
    if updates.get("role") == "super_admin" and u.role != "super_admin":
        raise HTTPException(403, "Only a Super Admin can grant the super_admin role")
    if user_id == u.user_id and ("role" in updates or updates.get("active") is False):
        raise HTTPException(400, "You cannot change your own role or deactivate yourself")
    if updates.get("supervisor_id") == user_id:
        raise HTTPException(400, "A user cannot supervise themselves")
    await validate_org_refs(u.company_id, updates.get("team_id"), updates.get("supervisor_id"))
    if updates.get("active") is True and not target.get("active", True):
        await enforce_seat_limit(u.company_id)
    if updates.get("active") is False and target.get("active", True):
        updates["deactivated_at"] = now_iso()  # payroll still counts them for the month they left
    if updates:
        await db.users.update_one({"id": user_id}, {"$set": updates})
        await audit(u.company_id, "user_updated", u.user_id, user_id, None,
                    {k: target.get(k) for k in updates.keys()}, updates)
    new_doc = await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})
    return new_doc

class TeamPatchIn(BaseModel):
    name: Optional[str] = None
    supervisor_id: Optional[str] = None  # "" to clear

@api.patch("/teams/{team_id}")
async def update_team(team_id: str, body: TeamPatchIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    team = await db.teams.find_one({"id": team_id, "company_id": u.company_id}, {"_id": 0})
    if not team:
        raise HTTPException(404, "Team not found")
    updates: Dict[str, Any] = {}
    if body.name is not None: updates["name"] = body.name
    if body.supervisor_id is not None:
        updates["supervisor_id"] = None if body.supervisor_id == "" else body.supervisor_id
    await validate_org_refs(u.company_id, None, updates.get("supervisor_id"))
    if updates:
        await db.teams.update_one({"id": team_id}, {"$set": updates})
        await audit(u.company_id, "team_updated", u.user_id, None, None,
                    {k: team.get(k) for k in updates.keys()}, updates)
    return await db.teams.find_one({"id": team_id}, {"_id": 0})

@api.delete("/teams/{team_id}")
async def delete_team(team_id: str, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    team = await db.teams.find_one({"id": team_id, "company_id": u.company_id}, {"_id": 0})
    if not team:
        raise HTTPException(404, "Team not found")
    # Unset team_id on any members
    moved = await db.users.update_many({"company_id": u.company_id, "team_id": team_id}, {"$set": {"team_id": None}})
    await db.teams.delete_one({"id": team_id})
    await audit(u.company_id, "team_deleted", u.user_id, None, None, team, None)
    return {"ok": True, "members_unassigned": moved.modified_count}

@api.post("/users")
async def create_user(body: CreateUserIn, u: TokenUser = Depends(current_user)):
    if u.role not in ("super_admin", "hr"):
        raise HTTPException(403, "Only Super Admin / HR can create users")
    if body.role not in ROLES:
        raise HTTPException(400, "Invalid role")
    if u.role == "hr" and body.role in ("super_admin",):
        raise HTTPException(403, "HR cannot create super_admin")
    check_password_strength(body.password)
    body.email = norm_email(body.email)
    existing = await db.users.find_one(email_query(body.email), {"_id": 0, "id": 1})
    if existing:
        raise HTTPException(400, "Email already exists")
    await validate_org_refs(u.company_id, body.team_id, body.supervisor_id)
    await enforce_seat_limit(u.company_id)
    if body.telegram_id and await db.users.find_one({"$or": [{"telegram_id": body.telegram_id}, {"telegram_chat_id": body.telegram_id}]}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "That Telegram id is already linked to another account")
    user_id = gen_id()
    doc = {
        "id": user_id, "company_id": u.company_id, "name": body.name, "email": body.email,
        "password_hash": hash_password(body.password), "role": body.role,
        "team_id": body.team_id, "supervisor_id": body.supervisor_id,
        "timezone": body.timezone, "language": body.language, "telegram_id": body.telegram_id,
        "profile_photo_url": None, "streak_count": 0,
        "notification_prefs": {"quiet_hours": None, "do_not_disturb": False},
        "badges": [], "created_at": now_iso(), "active": True,
    }
    await db.users.insert_one(doc)
    await audit(u.company_id, "user_created", u.user_id, user_id, None, None, {"role": body.role, "email": body.email})
    doc.pop("password_hash", None)
    doc.pop("_id", None)
    return doc

class BulkUserRowIn(BaseModel):
    name: str
    email: EmailStr
    password: Optional[str] = None
    role: str = "employee"
    team_name: Optional[str] = None
    supervisor_email: Optional[str] = None
    timezone: str = "UTC"
    language: str = "en"
    telegram_id: Optional[str] = None

class BulkUserImportIn(BaseModel):
    rows: List[BulkUserRowIn]
    create_missing_teams: bool = True

def _gen_default_password(name: str) -> str:
    # Random temp password (shown once to HR). Not derived from the user's name.
    import secrets
    return secrets.token_urlsafe(9)

@api.post("/users/bulk-import")
async def bulk_import_users(body: BulkUserImportIn, u: TokenUser = Depends(current_user)):
    if u.role not in ("super_admin", "hr"):
        raise HTTPException(403, "Only Super Admin / HR can bulk-import users")
    if not body.rows:
        raise HTTPException(400, "No rows to import")
    if len(body.rows) > 500:
        raise HTTPException(400, "Maximum 500 rows per import")
    company = await get_company(u.company_id)
    if not has_feature(company, "bulk_import"):
        raise HTTPException(402, "Bulk import is not included in your plan")
    seat_limit = PLANS[plan_of(company)]["max_users"]
    active_users = await db.users.count_documents({"company_id": u.company_id, "active": True})

    # Preload existing emails (case-insensitive) and teams scoped to this company
    existing_emails = {(d["email"] or "").lower() for d in await db.users.find({}, {"_id": 0, "email": 1}).to_list(50000)}
    teams = await db.teams.find({"company_id": u.company_id}, {"_id": 0}).to_list(2000)
    teams_by_name = {(t["name"] or "").strip().lower(): t for t in teams}
    company_users = await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "email": 1, "role": 1}).to_list(5000)
    users_by_email = {(usr["email"] or "").lower(): usr for usr in company_users}

    created, skipped, errors = [], [], []
    seen_in_batch = set()

    for idx, row in enumerate(body.rows):
        line = idx + 1
        try:
            email = (row.email or "").lower().strip()
            if not email or not row.name:
                errors.append({"row": line, "email": email, "error": "name and email are required"})
                continue
            if email in seen_in_batch:
                skipped.append({"row": line, "email": email, "reason": "duplicate in CSV"})
                continue
            seen_in_batch.add(email)
            if email in existing_emails:
                skipped.append({"row": line, "email": email, "reason": "email already exists"})
                continue
            if row.role not in ROLES:
                errors.append({"row": line, "email": email, "error": f"invalid role '{row.role}'"})
                continue
            if u.role == "hr" and row.role == "super_admin":
                errors.append({"row": line, "email": email, "error": "HR cannot create super_admin"})
                continue
            if row.password and len(row.password) < MIN_PASSWORD_LEN:
                errors.append({"row": line, "email": email, "error": f"password must be at least {MIN_PASSWORD_LEN} characters"})
                continue

            # Resolve team
            team_id = None
            if row.team_name:
                key = row.team_name.strip().lower()
                t = teams_by_name.get(key)
                if not t and body.create_missing_teams:
                    tid = gen_id()
                    new_team = {"id": tid, "company_id": u.company_id, "name": row.team_name.strip(), "supervisor_id": None, "created_at": now_iso()}
                    await db.teams.insert_one(new_team)
                    teams_by_name[key] = new_team
                    t = new_team
                if t:
                    team_id = t["id"]

            # Resolve supervisor by email
            supervisor_id = None
            if row.supervisor_email:
                sup_email = row.supervisor_email.lower().strip()
                sup = users_by_email.get(sup_email)
                if sup and sup.get("role") in ("supervisor", "hr", "super_admin"):
                    supervisor_id = sup["id"]
                elif sup_email:
                    errors.append({"row": line, "email": email, "error": f"supervisor '{sup_email}' not found or not a supervisor"})
                    continue

            if seat_limit is not None and active_users >= seat_limit:
                errors.append({"row": line, "email": email, "error": f"plan seat limit ({seat_limit}) reached"})
                continue
            password = row.password or _gen_default_password(row.name)
            user_id = gen_id()
            doc = {
                "id": user_id, "company_id": u.company_id, "name": row.name.strip(), "email": email,
                "password_hash": hash_password(password), "role": row.role,
                "team_id": team_id, "supervisor_id": supervisor_id,
                "timezone": row.timezone or "UTC", "language": row.language or "en",
                "telegram_id": row.telegram_id, "profile_photo_url": None, "streak_count": 0,
                "notification_prefs": {"quiet_hours": None, "do_not_disturb": False},
                "badges": [], "created_at": now_iso(), "active": True,
            }
            await db.users.insert_one(doc)
            existing_emails.add(email)
            active_users += 1
            users_by_email[email] = {"id": user_id, "email": email, "role": row.role}
            created.append({
                "row": line, "id": user_id, "email": email, "name": row.name.strip(),
                "role": row.role, "temp_password": password if not row.password else None,
            })
        except Exception as exc:
            errors.append({"row": line, "email": (row.email or ""), "error": str(exc)})

    await audit(u.company_id, "user_bulk_import", u.user_id, None, None, None,
                {"created": len(created), "skipped": len(skipped), "errors": len(errors)})
    return {
        "summary": {"total": len(body.rows), "created": len(created), "skipped": len(skipped), "errors": len(errors)},
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }

@api.get("/users")
async def list_users(u: TokenUser = Depends(current_user)):
    q = {"company_id": u.company_id}
    if u.role == "supervisor":
        q["$or"] = [{"supervisor_id": u.user_id}, {"id": u.user_id}]
    elif u.role in ("employee", "team_member", "developer"):
        # see teammates only
        if u.team_id:
            q["team_id"] = u.team_id
        else:
            q["id"] = u.user_id
    users = await db.users.find(q, {"_id": 0, "password_hash": 0}).to_list(2000)
    return users

@api.post("/teams")
async def create_team(body: CreateTeamIn, u: TokenUser = Depends(require_roles("super_admin", "hr"))):
    await validate_org_refs(u.company_id, None, body.supervisor_id)
    tid = gen_id()
    doc = {"id": tid, "company_id": u.company_id, "name": body.name, "supervisor_id": body.supervisor_id, "member_ids": [], "created_at": now_iso()}
    await db.teams.insert_one(doc)
    await audit(u.company_id, "team_created", u.user_id, None, None, None, {"team_id": tid, "name": body.name})
    doc.pop("_id", None)
    return doc

@api.get("/teams")
async def list_teams(u: TokenUser = Depends(current_user)):
    teams = await db.teams.find({"company_id": u.company_id}, {"_id": 0}).to_list(1000)
    return teams
