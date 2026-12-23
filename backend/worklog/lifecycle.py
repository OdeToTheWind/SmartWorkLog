"""Startup (indexes, storage, Telegram webhook), the scheduler and APK download routes."""
import os, asyncio, requests
from fastapi import HTTPException
from datetime import datetime, timezone
from fastapi.responses import FileResponse as _FileResponse
from worklog.config import DIGEST_HOUR_UTC, MAKE_WEBHOOK_SECRET, PUBLIC_BASE_URL, ROOT_DIR, SCHEDULER_ENABLED, TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET, log
from worklog.database import db
from worklog.common import SCHEDULED_JOBS, STARTUP_HOOKS, api
from worklog.files import init_storage
from worklog.reports import _run_digest_for_all_companies, _run_weekly_pdf_for_all_companies

# ---------- STARTUP ----------
async def _ensure_indexes():
    specs = [
        (db.users, [("id", 1)], {"unique": True}),
        (db.users, [("email", 1)], {"unique": True}),
        (db.users, [("company_id", 1), ("supervisor_id", 1)], {}),
        (db.users, [("telegram_chat_id", 1)], {"sparse": True}),
        (db.tasks, [("id", 1)], {"unique": True}),
        (db.tasks, [("company_id", 1), ("assigned_to_user_id", 1), ("archived", 1)], {}),
        (db.daily_updates, [("company_id", 1), ("user_id", 1), ("date", 1)], {"unique": True}),
        (db.notifications, [("company_id", 1), ("user_id", 1), ("created_at", -1)], {}),
        (db.audit_log, [("company_id", 1), ("timestamp", -1)], {}),
        (db.leaves, [("company_id", 1), ("user_id", 1)], {}),
        (db.attachments, [("id", 1)], {"unique": True}),
        (db.teams, [("id", 1)], {"unique": True}),
        (db.companies, [("id", 1)], {"unique": True}),
    ]
    for coll, keys, opts in specs:
        try:
            await coll.create_index(keys, **opts)
        except Exception as e:
            # e.g. existing duplicate emails with different case — fix the data, then restart
            log.warning(f"Index {coll.name}{keys} not created: {e}")

_scheduler = None


def _slot_key(job_id: str) -> str:
    """One run per job per minute across all servers (jobs fire at most once a minute)."""
    return f"{job_id}:{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M')}"


def _locked(job, job_id: str):
    """Wrap a job so only one process runs each firing, even with several web servers or workers."""
    async def run():
        try:
            await db.job_runs.insert_one({"_id": _slot_key(job_id), "job": job_id,
                                          "host": os.environ.get("HOSTNAME", "?"),
                                          "started_at": datetime.now(timezone.utc).isoformat()})
        except Exception:
            return  # another process already took this firing (duplicate _id)
        try:
            await job()
        except Exception as e:  # keep the scheduler alive; the error goes to logs / Sentry
            log.exception(f"scheduled job {job_id} failed: {e}")
    run.__name__ = f"locked_{job_id}"
    return run


def all_jobs():
    """(job, CronTrigger kwargs, id) for every scheduled job, core and extensions."""
    return [
        (_run_digest_for_all_companies, {"day_of_week": "mon-fri", "hour": DIGEST_HOUR_UTC, "minute": 0}, "daily_digest"),
        (_run_weekly_pdf_for_all_companies, {"day_of_week": "fri", "hour": DIGEST_HOUR_UTC, "minute": 5}, "weekly_pdf"),
        *SCHEDULED_JOBS,
    ]


def build_scheduler():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    sched = AsyncIOScheduler(timezone="UTC")
    for job, trigger_kwargs, job_id in all_jobs():
        sched.add_job(_locked(job, job_id), CronTrigger(**trigger_kwargs), id=job_id, replace_existing=True,
                      coalesce=True, misfire_grace_time=300)
    return sched


async def prepare():
    """Indexes, extension start-up hooks and storage — shared by the web app and the worker."""
    await _ensure_indexes()
    try:
        await db.job_runs.create_index("started_at", expireAfterSeconds=7 * 86400)
    except Exception as e:
        log.warning(f"job_runs index: {e}")
    for hook in STARTUP_HOOKS:
        await hook()
    await asyncio.to_thread(init_storage)


async def startup():
    global _scheduler
    await prepare()
    if not MAKE_WEBHOOK_SECRET:
        log.warning("MAKE_WEBHOOK_SECRET not set — /api/cron/* endpoints are disabled")
    if SCHEDULER_ENABLED:
        # Simplest setup: jobs inside the web process. For several web servers, set SCHEDULER_ENABLED=false
        # and run `python worker.py` once — either way the job lock prevents double runs.
        try:
            _scheduler = build_scheduler()
            _scheduler.start()
            log.info(f"Scheduler started in the web process ({len(all_jobs())} jobs)")
        except Exception as e:
            log.warning(f"Scheduler failed to start: {e}")
    # Configure Telegram webhook (with secret token) automatically if token + base URL are set
    if TELEGRAM_BOT_TOKEN and PUBLIC_BASE_URL:
        def _set_webhook():
            wh = f"{PUBLIC_BASE_URL}/api/telegram/webhook"
            r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook",
                              json={"url": wh, "secret_token": TELEGRAM_WEBHOOK_SECRET, "allowed_updates": ["message", "edited_message"]},
                              timeout=10)
            return wh, r.status_code, r.text[:200]
        try:
            wh, code, txt = await asyncio.to_thread(_set_webhook)
            if code == 200:
                log.info(f"Telegram webhook set → {wh}")
            else:
                log.warning(f"Telegram setWebhook failed: {txt}")
        except Exception as e:
            log.warning(f"Telegram setWebhook error: {e.__class__.__name__}")

def shutdown():
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)


_startup = startup  # older name

# Jira integration was removed per user request — see git history for the OAuth/sync code.

# ---------- ROUTES: APK DOWNLOAD (temporary, for internal testing) ----------

APK_PATH = os.environ.get("APK_PATH", str(ROOT_DIR.parent / "android" / "app-release-signed.apk"))

@api.get("/download/apk-status")
async def apk_status():
    """Public — returns whether the APK is currently available for download."""
    if os.path.exists(APK_PATH):
        size = os.path.getsize(APK_PATH)
        mtime = datetime.fromtimestamp(os.path.getmtime(APK_PATH), tz=timezone.utc).isoformat()
        return {"available": True, "size_bytes": size, "size_mb": round(size / 1024 / 1024, 2), "updated_at": mtime}
    return {"available": False}

@api.get("/download/apk")
async def download_apk():
    """Public download endpoint for the Smart WorkLog Android APK.
    Returns 404 if the build artifact hasn't been uploaded yet."""
    if not os.path.exists(APK_PATH):
        raise HTTPException(404, "APK not available yet")
    return _FileResponse(APK_PATH, media_type="application/vnd.android.package-archive", filename="SmartWorkLog.apk")
