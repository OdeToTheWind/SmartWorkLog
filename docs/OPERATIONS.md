# Operations: own hosting, monitoring and backups (roadmap 0.4)

The step-by-step move off Emergent is in [`VERCEL_DEPLOYMENT.md`](../VERCEL_DEPLOYMENT.md) (Vercel frontend + Railway backend + MongoDB Atlas) or [`MIGRATION.md`](../MIGRATION.md) (single VPS). This page covers what to switch on once you are there.

## Checklist
- [ ] Keys rotated first (roadmap 0.1, [`SECURITY.md`](../SECURITY.md)) — never deploy the old ones to the new host.
- [ ] Your domain: `app.<yourdomain>` → frontend, `api.<yourdomain>` → backend (or one domain with `/api` proxied).
- [ ] `PUBLIC_BASE_URL`, `CORS_ORIGINS`, `REACT_APP_BACKEND_URL` set to the new URLs; Telegram webhook re-registered (restart the backend).
- [ ] File storage: `STORAGE_BACKEND=s3` (Cloudflare R2 is cheapest — no egress fees).
- [ ] Error tracking: create a Sentry project, set `SENTRY_DSN` (the backend already depends on `sentry-sdk`). Personal data is not sent (`send_default_pii=False`).
- [ ] Uptime: point UptimeRobot / Better Stack at `https://api.<yourdomain>/api/health` every 1–5 min. It returns **200** when the database answers and **503** otherwise, with `version`, `uptime_s` and which storage / AI mode is active. Use the same path as the Railway health check.
- [ ] Backups (below), with a **tested** restore.
- [ ] Scheduled jobs (digest, weekly PDF, autopilot, retention, demo clean-up): run **`python worker.py`** as a separate service with `SCHEDULER_ENABLED=false` on the web servers — or, for a single small server, `SCHEDULER_ENABLED=true` there instead. Every firing takes a database lock (`job_runs`), so a job never runs twice even if both are on. `python worker.py --list` shows the jobs; `--run <job_id>` runs one now.

## Backups
MongoDB Atlas paid tiers include continuous backups — turn them on and still keep your own copy:

```bash
# daily at 02:17 UTC on any machine with mongodump (MongoDB Database Tools)
17 2 * * *  MONGO_URL=... DB_NAME=smart_worklog BACKUP_DIR=/var/backups/worklog \
            BACKUP_S3_URI=s3://my-backups/worklog  /opt/worklog/scripts/backup_mongo.sh
# weekly restore drill into a throw-away database — a backup counts as tested only once this passes
41 3 * * 0  MONGO_URL=... BACKUP_DIR=/var/backups/worklog  /opt/worklog/scripts/restore_test.sh
```

`backup_mongo.sh` keeps 14 days locally (`KEEP_DAYS`) and copies each archive off-site when `BACKUP_S3_URI` is set. Attachments live in your bucket: enable bucket versioning or lifecycle rules there.

## Code layout
`backend/server.py` only assembles the app. The core is the `backend/worklog/` package: `config`, `database`, `common` (router, auth, scoping, audit), `ai`, `routes_auth`, `routes_people`, `routes_tasks`, `routes_updates`, `files`, `telegram_bot`, `reports`, `lifecycle` (start-up, scheduler). Product modules sit beside it: `advanced.py` (plans, work log, Jarvis, autopilot), `billing.py`, `seed.py`; operator tools: `manage.py`, `worker.py`.
