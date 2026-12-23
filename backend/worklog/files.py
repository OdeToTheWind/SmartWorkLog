"""Attachments and object storage (see storage.py)."""
import asyncio, storage
from fastapi import Depends, HTTPException, UploadFile, File, Query, Header, Response
from typing import Optional, Dict, Any
from worklog.config import APP_NAME
from worklog.database import db
from worklog.common import TokenUser, api, can_view_task, current_user, gen_id, now_iso, supervised_ids, user_from_token

# ---------- OBJECT STORAGE (S3-compatible, local disk or Emergent — see storage.py) ----------

def init_storage() -> Optional[str]:
    return storage.init()

def _storage_missing(e: Exception) -> bool:
    if isinstance(e, FileNotFoundError):
        return True
    code = getattr(getattr(e, "response", None), "status_code", None)
    if code == 404:
        return True
    err = getattr(e, "response", None)
    return isinstance(err, dict) and err.get("Error", {}).get("Code") in ("NoSuchKey", "404")

def put_object(path: str, data: bytes, content_type: str) -> dict:
    try:
        return storage.put(path, data, content_type)
    except storage.StorageUnavailable:
        raise HTTPException(503, "File storage is not configured")

def get_object(path: str):
    try:
        return storage.get(path)
    except storage.StorageUnavailable:
        raise HTTPException(503, "File storage is not configured")
    except Exception as e:
        if _storage_missing(e):
            raise HTTPException(404, "File not found in storage")
        raise

def delete_object(path: str) -> bool:
    """Best-effort hard delete from object storage (used by the GDPR purge)."""
    return storage.delete(path)

MIME_BY_EXT = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
               "pdf": "application/pdf", "gif": "image/gif", "webp": "image/webp"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# First bytes of each allowed type, so a renamed HTML/SVG file cannot be served as an "image".
_MAGIC = {"jpg": [b"\xff\xd8\xff"], "jpeg": [b"\xff\xd8\xff"], "png": [b"\x89PNG\r\n\x1a\n"],
          "pdf": [b"%PDF-"], "gif": [b"GIF87a", b"GIF89a"], "webp": [b"RIFF"]}

@api.post("/files/upload")
async def upload_file(file: UploadFile = File(...), task_id: Optional[str] = Query(None),
                      daily_update_date: Optional[str] = Query(None),
                      u: TokenUser = Depends(current_user)):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, "File exceeds 5MB")
    ext = (file.filename or "bin").rsplit(".", 1)[-1].lower()
    if ext not in MIME_BY_EXT:
        raise HTTPException(400, f"Unsupported file type .{ext} — allowed: jpg/png/pdf/gif/webp")
    if not any(data.startswith(m) for m in _MAGIC[ext]) or (ext == "webp" and data[8:12] != b"WEBP"):
        raise HTTPException(400, "File content does not match its extension")
    if task_id:
        t = await db.tasks.find_one({"id": task_id, "company_id": u.company_id}, {"_id": 0})
        if not t or not await can_view_task(u, t):
            raise HTTPException(404, "Task not found")
    fid = gen_id()
    path = f"{APP_NAME}/{u.company_id}/{u.user_id}/{fid}.{ext}"
    result = await asyncio.to_thread(put_object, path, data, MIME_BY_EXT[ext])
    doc = {
        "id": fid, "company_id": u.company_id, "user_id": u.user_id,
        "storage_path": result["path"], "original_filename": file.filename,
        "content_type": MIME_BY_EXT[ext], "size": result.get("size", len(data)),
        "task_id": task_id, "daily_update_date": daily_update_date,
        "is_deleted": False, "created_at": now_iso(),
    }
    await db.attachments.insert_one(doc)
    doc.pop("_id", None)
    return doc

async def _can_view_attachment(u: TokenUser, rec: dict) -> bool:
    if rec["company_id"] != u.company_id:
        return False
    if u.role in ("hr", "super_admin") or rec["user_id"] == u.user_id:
        return True
    if u.role == "supervisor" and rec["user_id"] in await supervised_ids(u):
        return True
    if rec.get("task_id"):
        t = await db.tasks.find_one({"id": rec["task_id"], "company_id": u.company_id}, {"_id": 0})
        return bool(t) and await can_view_task(u, t)
    return False

@api.get("/files/{file_id}")
async def serve_file(file_id: str, auth: Optional[str] = Query(None),
                     authorization: Optional[str] = Header(None)):
    # Authenticate via header OR ?auth=token (for <img src>)
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1]
    elif auth:
        token = auth
    if not token:
        raise HTTPException(401, "Missing token")
    u = await user_from_token(token)
    rec = await db.attachments.find_one({"id": file_id, "is_deleted": False}, {"_id": 0})
    if not rec or not await _can_view_attachment(u, rec):
        raise HTTPException(404, "Not found")
    data, ct = await asyncio.to_thread(get_object, rec["storage_path"])
    return Response(content=data, media_type=rec.get("content_type", ct),
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                             "Content-Security-Policy": "default-src 'none'; sandbox"})

@api.get("/files")
async def list_files(u: TokenUser = Depends(current_user), task_id: Optional[str] = None,
                     daily_update_date: Optional[str] = None):
    q: Dict[str, Any] = {"company_id": u.company_id, "is_deleted": False}
    if task_id: q["task_id"] = task_id
    if daily_update_date: q["daily_update_date"] = daily_update_date
    if u.role in ("employee", "team_member", "developer"):
        q["user_id"] = u.user_id
    elif u.role == "supervisor":
        q["user_id"] = {"$in": await supervised_ids(u) + [u.user_id]}
    items = await db.attachments.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    return items

@api.delete("/files/{file_id}")
async def delete_file(file_id: str, u: TokenUser = Depends(current_user)):
    rec = await db.attachments.find_one({"id": file_id, "company_id": u.company_id}, {"_id": 0})
    if not rec:
        raise HTTPException(404, "Not found")
    allowed = rec["user_id"] == u.user_id or u.role in ("hr", "super_admin") or (
        u.role == "supervisor" and rec["user_id"] in await supervised_ids(u))
    if not allowed:
        raise HTTPException(403, "Not allowed")
    await db.attachments.update_one({"id": file_id}, {"$set": {"is_deleted": True}})
    return {"ok": True}
