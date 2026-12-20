"""Pluggable object storage for attachments and generated reports.

Pick a backend with STORAGE_BACKEND, or leave it empty to auto-detect:
  s3       — any S3-compatible bucket (AWS S3, Cloudflare R2, MinIO, Backblaze B2).
             S3_BUCKET (required), S3_ENDPOINT_URL (non-AWS), S3_REGION,
             AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (or an instance role).
  local    — files on disk under STORAGE_DIR (a persistent volume on a VPS / Docker).
  emergent — Emergent managed storage (needs EMERGENT_LLM_KEY); the original setup.
Auto-detect order: S3_BUCKET → s3, EMERGENT_LLM_KEY → emergent, STORAGE_DIR → local.
With none configured, uploads answer 503 and the rest of the app works normally.

Every function is blocking; call them through asyncio.to_thread.
"""
import logging
import os
from pathlib import Path
from typing import Optional, Tuple

import requests

log = logging.getLogger("worklog.storage")

EMERGENT_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"


class StorageUnavailable(Exception):
    pass


def backend() -> Optional[str]:
    explicit = os.environ.get("STORAGE_BACKEND", "").strip().lower()
    if explicit:
        if explicit not in ("s3", "local", "emergent"):
            raise RuntimeError(f"STORAGE_BACKEND must be s3, local or emergent (got {explicit!r})")
        return explicit
    if os.environ.get("S3_BUCKET"):
        return "s3"
    if os.environ.get("EMERGENT_LLM_KEY"):
        return "emergent"
    if os.environ.get("STORAGE_DIR"):
        return "local"
    return None


# ---------- emergent ----------
_emergent_key: Optional[str] = None


def _emergent() -> str:
    global _emergent_key
    if _emergent_key:
        return _emergent_key
    key = os.environ.get("EMERGENT_LLM_KEY", "")
    if not key:
        raise StorageUnavailable("EMERGENT_LLM_KEY is not set")
    try:
        r = requests.post(f"{EMERGENT_URL}/init", json={"emergent_key": key}, timeout=15)
        r.raise_for_status()
        _emergent_key = r.json()["storage_key"]
        return _emergent_key
    except Exception as e:  # network / auth problems → behave as "not configured"
        raise StorageUnavailable(f"Emergent storage init failed: {e}") from e


# ---------- s3 ----------
_s3 = None


def _s3_client():
    global _s3
    if _s3 is None:
        import boto3
        _s3 = boto3.client("s3", endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
                           region_name=os.environ.get("S3_REGION") or None)
    return _s3


def _bucket() -> str:
    b = os.environ.get("S3_BUCKET", "")
    if not b:
        raise StorageUnavailable("S3_BUCKET is not set")
    return b


# ---------- local ----------
def _local_path(path: str) -> Path:
    root = Path(os.environ.get("STORAGE_DIR") or "uploads").resolve()
    p = (root / path).resolve()
    if root != p and root not in p.parents:  # keys are server-generated, but never escape the root
        raise ValueError("Invalid storage path")
    return p


# ---------- public API ----------
def init() -> Optional[str]:
    """Check the configured backend at startup; returns its name, or None if unavailable."""
    kind = backend()
    if not kind:
        log.info("No object storage configured — uploads disabled (see backend/storage.py)")
        return None
    try:
        if kind == "emergent":
            _emergent()
        elif kind == "s3":
            _s3_client().head_bucket(Bucket=_bucket())
        else:
            _local_path("").mkdir(parents=True, exist_ok=True)
        log.info(f"Object storage: {kind}")
        return kind
    except Exception as e:
        log.warning(f"Object storage ({kind}) not available: {e}")
        return None


def put(path: str, data: bytes, content_type: str) -> dict:
    kind = backend()
    if kind == "emergent":
        r = requests.put(f"{EMERGENT_URL}/objects/{path}",
                         headers={"X-Storage-Key": _emergent(), "Content-Type": content_type},
                         data=data, timeout=120)
        r.raise_for_status()
        return r.json()
    if kind == "s3":
        _s3_client().put_object(Bucket=_bucket(), Key=path, Body=data, ContentType=content_type)
        return {"path": path, "size": len(data)}
    if kind == "local":
        p = _local_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(p)
        return {"path": path, "size": len(data)}
    raise StorageUnavailable("No object storage configured")


def get(path: str) -> Tuple[bytes, str]:
    kind = backend()
    if kind == "emergent":
        r = requests.get(f"{EMERGENT_URL}/objects/{path}", headers={"X-Storage-Key": _emergent()}, timeout=60)
        r.raise_for_status()
        return r.content, r.headers.get("Content-Type", "application/octet-stream")
    if kind == "s3":
        o = _s3_client().get_object(Bucket=_bucket(), Key=path)
        return o["Body"].read(), o.get("ContentType") or "application/octet-stream"
    if kind == "local":
        p = _local_path(path)
        if not p.is_file():
            raise FileNotFoundError(path)
        return p.read_bytes(), "application/octet-stream"  # callers use the type stored in the DB
    raise StorageUnavailable("No object storage configured")


def delete(path: str) -> bool:
    """Best-effort hard delete (used by the GDPR purge)."""
    kind = backend()
    if not path or not kind:
        return False
    try:
        if kind == "emergent":
            r = requests.delete(f"{EMERGENT_URL}/objects/{path}", headers={"X-Storage-Key": _emergent()}, timeout=30)
            return r.status_code < 400
        if kind == "s3":
            _s3_client().delete_object(Bucket=_bucket(), Key=path)
            return True
        p = _local_path(path)
        if p.is_file():
            p.unlink()
        return True
    except Exception as e:
        log.warning(f"Storage delete failed for {path}: {e}")
        return False
