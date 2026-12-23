# Smart WorkLog AI

> **AI-powered workforce daily-update and task management system, available as a Website AND an Android APK.**

[![stack](https://img.shields.io/badge/stack-FastAPI%20%2B%20React%20%2B%20MongoDB-2563eb)]() [![ai](https://img.shields.io/badge/AI-Gemini%202.5%20Flash-7c3aed)]() [![pwa](https://img.shields.io/badge/PWA-Android%20Ready-10b981)]()

---

## Table of Contents

1. [What it is](#what-it-is)
2. [Two ways to use it](#two-ways-to-use-it)
3. [Feature list](#feature-list)
   - [Plans: solo → enterprise](#plans-solo--enterprise)
   - [Jarvis, Work log & Autopilot](#jarvis-work-log--autopilot)
4. [Architecture](#architecture)
5. [Tech stack](#tech-stack)
6. [Six roles & RBAC](#six-roles--rbac)
7. [API reference](#api-reference)
8. [AI behaviour](#ai-behaviour)
9. [Light / Dark mode](#light--dark-mode)
10. [Telegram bot](#telegram-bot)
11. [Make.com automations](#makecom-automations)
12. [Jira integration](#jira-integration)
13. [PWA + Android APK distribution](#pwa--android-apk-distribution)
14. [Local development](#local-development)
15. [Environment & keys](#environment--keys)
16. [Migrating off Emergent](#migrating-off-emergent)
17. [Related docs](#related-docs)

---

## What it is

Smart WorkLog AI is a **multi-tenant SaaS** that lets distributed teams submit free-text daily updates which **Gemini 2.5 Flash** parses into structured data (mood, summary, blockers, urgency). Managers see real-time dashboards; HR gets weekly PDFs; supervisors get escalation alerts on critical-priority tasks. On top of that sit **Jarvis** (an AI assistant), automatic **work logs and timesheets**, an **autopilot** that spots risks, and **plans from a free solo workspace to Enterprise** with billing. The same workflows are available via:

- **Web app** — responsive, installable PWA, light/dark mode, public landing / pricing / legal pages and a live demo
- **Android app** — signed APK (TWA wrapper of the web app), distributed directly to teams
- **Telegram bot** — two-way: post updates, log time, create tasks, request leave, ask Jarvis, approve AI suggestions

It is plain FastAPI + React + MongoDB and runs on any host — see [`docs/OPERATIONS.md`](./docs/OPERATIONS.md). For users of a workspace, see the [help guide](./docs/HELP.md). Product roadmap: [`ROADMAP.md`](./ROADMAP.md).

---

## Two ways to use it

### 1) The Website (Primary)

Open your deployment's URL (for example `https://app.your-domain.com`) in any modern browser. New organisations sign up from the landing page (`/`) or try the sample workspace at `/demo`. There are **no default accounts**: the first person to register a company becomes its Super Admin.

### 2) The Android App (Internal Distribution)

Smart WorkLog is also packaged as a **signed Android APK** (a TWA wrapper that loads the web app). Distribute it directly to your team (download link, WhatsApp / Slack / email, QR code); installers allow "Install from this source" once. **Web/UI changes need no rebuild.** Build kit: `android/` and `./build.sh`; guide: [`PLAYSTORE_UPLOAD.md`](./PLAYSTORE_UPLOAD.md).

---

## Feature list

### Core
- **6-role RBAC**: Super Admin > HR Manager > Supervisor > Developer > Team Member > Employee
- **Multi-tenant data isolation** — every record scoped to `company_id` (queryable only by the same tenant)
- **JWT-based auth** — 7-day token re-validated against the database on every request (deactivation, role changes and password/email changes take effect immediately), bcrypt password hashing, login rate limiting
- **5 role-specific dashboards** — each shows what *that* role actually cares about

### Daily updates & AI
- Free-text submission (web or Telegram)
- Gemini 2.5 Flash extracts: mood (1-5), one-line AI summary, blocker detection, language detection
- Mood heatmap (Recharts) per team
- 14-day streak counter + badges (gamification)

### Tasks
- Personal / Team / Recurring task types
- Priority escalation flow — must give a reason + "sacrifice" when bumping a task to *critical*
- Three views: **Table**, **Kanban**, **Grid**
- Attachments (images / PDF, 5 MB each) in your S3-compatible bucket or local storage

### People & Teams
- **Self-service password change** (lock icon in sidebar) — required current password, strength meter
- **Self-service email change** (envelope icon in sidebar) — re-issues JWT in-place
- **Bulk CSV import** of up to 500 people (HR/Super Admin only) — auto-creates missing teams, resolves supervisors by email, generates temp passwords
- **GDPR right-to-delete** — HR can purge any user with audit trail

### Communications
- **Two-way Telegram bot** — `/start` auto-links account, then post daily updates, create tasks with `/newtask`, request leave, ask AI questions in 7 languages
- **In-app notifications** with do-not-disturb / quiet hours
- **Make.com automations** — Daily Digest at 18:00 IST + Friday Weekly PDF report

### Polish
- **Light / Dark mode** with system-preference detection (zinc-950 / zinc-50 / zinc-800 dark palette)
- **AI-distinct CTAs** — Gemini-powered buttons use a signature indigo→purple→pink gradient
- **7-language i18n** with RTL for Arabic/Urdu
- **PWA** — installable on Android, offline-capable, dark-mode aware status bar
- **Audit log** — every state change recorded with `who/what/when/why`
- **Weekly leaderboard** — streaks, points, badges

### Plans: solo → enterprise

Every workspace has a plan (picked at sign-up, changed later by the Super Admin on the **Workspace** page). There is no billing integration yet — the plan is a field on the company, so wire your payment provider to `PATCH /api/workspace/plan`.

| Plan | Seats | AI requests / day | Adds |
| --- | --- | --- | --- |
| **Solo** | 1 | 150 | Jarvis, work log & timesheets, autopilot — a single-person workspace with no people / leave / leaderboard screens |
| **Team** (default) | 25 | 1,000 | Teams, bulk CSV import, team timesheets |
| **Business** | 250 | 5,000 | Audit-log CSV export |
| **Enterprise** | unlimited | unlimited | Data-retention policy (auto-purge time entries, AI logs and resolved insights after N ≥ 30 days) |

Seat limits are enforced when creating, importing or reactivating users (HTTP 402); a plan cannot be downgraded below the current head-count. Workspace settings (HR / Super Admin): auto-timer on/off, autopilot on/off, workday length, weekly overload threshold, retention.

### Jarvis, Work log & Autopilot

All AI features follow one rule: **AI suggests, a human confirms.** Anything that changes data is stored as a *proposed action* (`ai_actions`); it runs only when someone with permission clicks **Approve** (web) or sends `/approve <id>` (Telegram), and it then runs with *that person's* permissions. Approval is atomic, so an action can never run twice; unapproved actions expire after 7 days. Every decision is written to the audit log.

- **Jarvis** (`/jarvis`, ⌘/Ctrl-J anywhere) — a chat assistant with voice input and spoken replies. It answers from live data (my tasks, task search, team overview, blockers, timesheets, risks) and can *propose* tasks, status changes, priority changes, time entries, leave requests and nudges. Uses Gemini function calling when `GEMINI_API_KEY` is set; otherwise a rule-based mode understands the common commands ("what's on my plate", "create task … high due 2030-01-15", "log 2h on …", "who is blocked").
- **Work log** (`/worklog`) — one-click timer (shown in the sidebar), manual entries, weekly timesheet per person, CSV export (and team CSV for managers). **Auto-timer**: moving your own task to *In progress* starts its timer; moving it on stops it. Entries are capped at 12 h and a forgotten timer is capped at the workday length. **Draft from my activity** writes today's update from tracked time and task changes — you review it, then submit it as the daily update.
- **Autopilot** (`/autopilot`) — scans each workspace hourly (and on demand) for SLA breaches on critical tasks, overdue and stale tasks, long-blocked work, overloaded people, missed daily updates (approved leave excluded) and burnout risk. Each risk becomes an insight, often with a suggested fix (e.g. reassign to the least-loaded teammate, nudge the assignee) sent to HR / Super Admin / the person's supervisor for approval. Insights resolve themselves when the problem goes away. Employees only see their own non-sensitive insights. A daily briefing summarises it all.

---

## Architecture

```
                    ┌──────────────────────────────────────────────────────┐
                    │           Smart WorkLog AI — Single-tenant deploy    │
                    └──────────────────────────────────────────────────────┘

   ┌──────────────┐                                              ┌────────────────────┐
   │ Web (React)  │  ◄─────────  HTTPS  ───────────────────►     │   FastAPI Backend  │
   │ + PWA + APK  │              JWT                              │   (Python 3.11)    │
   └──────────────┘                                              └────────┬───────────┘
                                                                          │
                       ┌──────────────────────────────────────┬───────────┼───────────┬─────────────────┐
                       ▼                                      ▼           ▼           ▼                 ▼
                ┌───────────┐                          ┌─────────────┐  ┌───────┐ ┌──────────┐   ┌─────────────┐
                │ MongoDB    │                          │ Gemini 2.5  │  │ Telegram │ │ Make.com │   │ S3 / R2 / … │
                │ (multi-    │                          │ Flash       │  │ Bot API │ │ Webhooks │   │ (object     │
                │  tenant)   │                          │ (Google)    │  │         │ │          │   │  storage)   │
                └───────────┘                          └─────────────┘  └───────┘ └──────────┘   └─────────────┘
```

- **Multi-tenancy**: every collection has a `company_id` field; all queries automatically filter by the JWT's company_id claim
- **Code layout**: `backend/worklog/` package (config, database, auth/common, routes per area, Telegram, reports, lifecycle), product modules `advanced.py` / `billing.py` / `seed.py`, a separate `worker.py` for scheduled jobs — see [`docs/OPERATIONS.md`](./docs/OPERATIONS.md)
- **AI**: direct `google-genai` SDK call to Google's Gemini 2.5 Flash with the user's `GEMINI_API_KEY`
- **Object storage**: pluggable (`backend/storage.py`) — any S3-compatible bucket (`STORAGE_BACKEND=s3`: AWS S3, Cloudflare R2, Backblaze B2, MinIO), a local folder (`STORAGE_BACKEND=local`) or Emergent's managed storage (`EMERGENT_LLM_KEY`)

---

## Tech stack

| Layer        | Technology                                                   |
| ------------ | ------------------------------------------------------------ |
| Frontend     | React 18 + Tailwind CSS + shadcn/ui + Phosphor Icons + Recharts |
| State / data | Axios + React Router + React Context                         |
| Backend      | FastAPI 0.110 + Pydantic + Motor (async MongoDB driver)      |
| Database     | MongoDB 7                                                    |
| AI           | **Gemini 2.5 Flash** via `google-genai` SDK 2.0.1            |
| Auth         | PyJWT + bcrypt                                               |
| Scheduling   | APScheduler (in-process)                                     |
| Telegram     | `python-telegram-bot` via plain HTTPS webhook                |
| File storage | S3-compatible bucket, local disk, or Emergent (`backend/storage.py`) |
| PDF          | ReportLab                                                    |
| Android      | Bubblewrap (TWA wrapper around the PWA)                      |
| Hosting      | Any: Vercel + Railway, a VPS, Docker, or Emergent             |

---

## Six roles & RBAC

| Role          | Sees on Dashboard                          | Can create tasks    | Can manage people    | Can purge users | Sees audit log |
| ------------- | ------------------------------------------ | -------------------- | -------------------- | --------------- | -------------- |
| Super Admin   | Cross-company overview, integrations       | Yes (any)            | Yes (incl. other admins) | Yes         | Yes (full)     |
| HR Manager    | Company health, leaderboard, SLA widget    | Yes                  | Yes                  | Yes             | Yes            |
| Supervisor    | Team kanban + team mood                    | Yes (team only)      | Edit team members    | No              | Team only      |
| Developer     | Personal kanban + integrations             | Yes (own)            | No                   | No              | Own only       |
| Team Member   | Personal task list                         | Yes (own)            | No                   | No              | Own only       |
| Employee      | Personal task list                         | Yes (own)            | No                   | No              | Own only       |

All API endpoints enforce these rules server-side. Front-end nav items are filtered by role too.

---

## API reference

A condensed view. Every endpoint is under `/api/` and (except auth) requires `Authorization: Bearer <jwt>`.

### Auth
| Method | Path                          | Description                                            |
| ------ | ----------------------------- | ------------------------------------------------------ |
| POST   | `/auth/register-company`      | Create company + super admin in one step               |
| POST   | `/auth/login`                 | Returns `{token, user}`                                |
| GET    | `/auth/me`                    | Current user (without password hash)                   |
| POST   | `/auth/change-password`       | `{current_password, new_password}` — 8 char min        |
| POST   | `/auth/change-email`          | `{current_password, new_email}` — re-issues JWT        |

### Users & Teams
| Method | Path                              | Roles            | Notes                                                  |
| ------ | --------------------------------- | ---------------- | ------------------------------------------------------ |
| POST   | `/users`                          | super_admin, hr  | Create user                                            |
| POST   | `/users/bulk-import`              | super_admin, hr  | CSV bulk import (up to 500 rows)                       |
| GET    | `/users`                          | all              | Scoped list (supervisor sees own team)                 |
| PATCH  | `/users/me`                       | all              | Update own timezone, language, Telegram handle, prefs  |
| DELETE | `/users/{id}/purge`               | hr, super_admin  | GDPR purge — needs `{"confirmation_text": "DELETE PERMANENTLY"}` |
| POST   | `/teams`                          | super_admin, hr  | Create team                                            |
| GET    | `/teams`                          | all              | List teams                                             |

### Tasks
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| POST   | `/tasks`                          | Create personal / team / recurring task                                     |
| GET    | `/tasks?status=&assignee=&team=`  | Filterable list                                                             |
| PATCH  | `/tasks/{id}`                     | Update fields (priority bump requires `reason` + `sacrifice`)              |
| DELETE | `/tasks/{id}`                     | Soft archive                                                                |

### Daily updates
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| POST   | `/daily-updates`                  | Submit raw text + mood → AI parses it inline, returns summary + streak     |
| GET    | `/daily-updates?date=`            | History (filtered by date, user)                                            |

### Leave & notifications
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| POST   | `/leave-requests`                 | Submit leave request                                                        |
| POST   | `/leave-requests/{id}/decision`   | HR / Supervisor approve or reject                                           |
| GET    | `/notifications`                  | In-app inbox                                                                |

### Admin & cron
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| POST   | `/admin/run-digest-now`           | Manual daily digest fire (hr/super_admin)                                   |
| POST   | `/admin/run-weekly-pdf-now`       | Manual Friday-PDF fire                                                      |
| POST   | `/cron/generate-digest`           | Called by Make.com on schedule (uses `MAKE_WEBHOOK_SECRET`)                 |
| POST   | `/cron/generate-weekly-pdf`       | Called by Make.com on schedule                                              |
| POST   | `/telegram/webhook`               | Inbound Telegram bot updates                                                |

### Workspace, work log, Jarvis & autopilot
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| GET    | `/workspace`                      | Plan, settings, usage, plan catalogue                                       |
| PATCH  | `/workspace/plan`                 | Change plan (super_admin)                                                   |
| PATCH  | `/workspace/settings`             | Auto-timer, autopilot, workday, overload threshold, retention (hr/super_admin) |
| GET    | `/workspace/audit-export.csv`     | Audit log as CSV (Business+)                                                |
| POST   | `/time/start`, `/time/stop`       | Start / stop your timer (optionally on a task)                              |
| GET    | `/time/running`                   | Your running timer                                                          |
| GET/POST | `/time/entries`                 | List (scoped by role) / add a manual entry                                  |
| DELETE | `/time/entries/{id}`              | Delete your entry (managers: their reports')                                |
| GET    | `/time/timesheet`, `/time/export.csv` | Weekly timesheet / CSV export                                           |
| GET    | `/worklog/activity`               | Today's tracked time + task changes                                         |
| POST   | `/worklog/draft`                  | AI draft of today's update (not saved)                                      |
| POST   | `/jarvis/chat`                    | Ask Jarvis; returns an answer + proposed actions                            |
| GET    | `/jarvis/suggestions`             | Context-aware prompt suggestions                                            |
| GET    | `/ai/actions`                     | Proposed actions you created or can approve                                 |
| POST   | `/ai/actions/{id}/approve` · `/reject` | Decide a proposed action                                               |
| GET    | `/autopilot/insights`, `/autopilot/briefing` | Risks (scoped) / daily briefing                                  |
| POST   | `/autopilot/run`                  | Scan now (managers; 60 s cooldown)                                          |
| POST   | `/autopilot/insights/{id}/dismiss` | Dismiss a risk                                                             |
| POST   | `/cron/autopilot`                 | Scheduled scan for every workspace (uses `MAKE_WEBHOOK_SECRET`)             |

### APK distribution (temporary, internal testing)
| Method | Path                              | Description                                                                 |
| ------ | --------------------------------- | --------------------------------------------------------------------------- |
| GET    | `/download/apk-status`            | Public — returns `{available, size_bytes, size_mb, updated_at}`              |
| GET    | `/download/apk`                   | Public — serves `app-release-signed.apk` if present, 404 otherwise          |

Frontend banner (`ApkDownloadBanner`) auto-shows on Login + every authenticated page when the APK file is uploaded to `/app/android/app-release-signed.apk`. Remove this facility once distribution moves to a permanent channel (Drive link, Play Store, MDM).

Full API documentation with request/response examples lives in the codebase at `/app/backend/server.py` (search for `@api.`).

---

## AI behaviour

**Model**: `gemini-2.5-flash` via `google-genai` SDK (direct Google API).

What the AI does:
1. **Parse daily updates** — extracts mood score, one-line summary, blocker mentions
2. **Parse Telegram messages** — converts free text like "remind me to ship the auth fix by Friday, high priority" into a structured task
3. **Translate replies** — bot replies in the user's preferred language (7 supported)
4. **Auto-detect blockers** — flags blockers in updates for supervisor notification

System prompts are deliberately strict and JSON-shaped where structured output is needed (mood parsing, task creation), and natural-language elsewhere (chat replies). All AI calls live in `_gemini_call()` in `server.py`.

If `GEMINI_API_KEY` is empty or the call fails, the app gracefully degrades — daily updates save as raw text without an AI summary, and the bot replies with an echo. No feature *requires* AI to function.

---

## Light / Dark mode

Three-state toggle via the sidebar footer icon (sun/moon/desktop):

- **System** (default) — honors `prefers-color-scheme`
- **Light** — shadcn defaults
- **Dark** — `bg-zinc-950` / `text-zinc-50` / `border-zinc-800`

Preference persisted in `localStorage.worklog_theme`. Status-bar meta tags also flip for true edge-to-edge dark display on Android. AI-driven buttons (Daily Update parse, Jira sync, PWA install banner) always use the **indigo → purple → pink** signature gradient (via the `ai-gradient` utility class) regardless of theme — so AI actions are visually distinct from regular CTAs.

---

## Telegram bot

After setting `TELEGRAM_BOT_TOKEN` and `PUBLIC_BASE_URL`, the backend registers the webhook at startup **with a secret token** (`TELEGRAM_WEBHOOK_SECRET`, derived from the bot token if not set). Requests without Telegram's `X-Telegram-Bot-Api-Secret-Token` header are rejected, so nobody can forge messages on behalf of a user. Only private chats are handled.

Linking: the user saves their `@username` (or numeric chat id) on the **History** page, then sends `/start` to the bot, which binds the chat automatically. A Telegram account can be linked to only one WorkLog user.

Commands:
| Command / text                    | What it does                                                                   |
| --------------------------------- | ------------------------------------------------------------------------------ |
| `/start`                          | Link the chat (first time) / show help                                         |
| `/tasks`                          | List your open tasks                                                           |
| `/newtask <text>` or `new task: …` | Natural language → structured task ("ship auth fix by Friday high priority")  |
| `/acknowledge`                    | Acknowledge your oldest unacknowledged critical task                          |
| `/leave`                          | Request leave for tomorrow                                                     |
| `/teamstatus`                     | Today's update count & mood for your reports (supervisor / HR)               |
| `/criticaltasks`                  | Open critical tasks (supervisor: own reports; HR: company)                   |
| `/teammood`, `/pendingleaves`     | 7-day mood / pending leave requests (HR)                                      |
| `/jarvis <question>` or `/ask …`  | Ask Jarvis; proposed actions come back with an 8-character id               |
| `/pending`                        | Proposed actions waiting for you                                              |
| `/approve <id>`, `/reject <id>`   | Decide a proposed action                                                      |
| `/log 2h fixed login` (or `45m`)  | Add a time entry for today                                                    |
| any other text                    | Logged as today's daily update (AI-parsed)                                    |

All replies are auto-translated to the user's preferred language.

---

## Make.com automations

Two scenarios, both **scheduled in Make** (not in the backend), both authenticated via `MAKE_WEBHOOK_SECRET` — send it in an `X-Make-Secret` header (the old `?secret=` query parameter still works but leaks into access logs). The endpoints are disabled while `MAKE_WEBHOOK_SECRET` is empty:

1. **Daily Digest** — Mon–Fri 18:00 IST → calls `/api/cron/generate-digest` for each company → backend produces a per-team summary → Make routes it to email / Slack / wherever
2. **Friday Weekly PDF** — Friday 18:05 IST → calls `/api/cron/generate-weekly-pdf` → backend builds a ReportLab PDF with the week's stats → returns a public URL → Make emails it to HR
3. **Autopilot** (optional) — hourly → calls `/api/cron/autopilot` → scans every workspace with autopilot enabled

The backend also has an in-process **APScheduler** fallback that runs the same cron jobs locally if `SCHEDULER_ENABLED=true` — useful when Make.com isn't configured. It also runs the autopilot hourly (minute 17) and the retention purge daily (02:41 UTC).

---

## Jira integration

> **Removed in February 2026 per user request.** All `/api/integrations/jira/*` routes, the `JIRA_*` env vars, the Integrations page, and the sidebar nav entry have been removed. The code is recoverable from git history if you ever want to re-enable it.

---

## PWA + Android APK distribution

### Web → PWA installation (any role)

On Chrome / Edge / Samsung Internet / Brave on Android:
1. Open the URL → an in-app gradient banner appears at bottom-right ("Install Smart WorkLog")
2. Tap **Install** → app icon appears on home screen
3. Tap the icon → opens fullscreen, no browser chrome (`display: standalone`)

On iOS Safari → Share → "Add to Home Screen" (no auto-prompt — iOS limitation).

### Android APK (current distribution model)

Smart WorkLog is also wrapped as a signed Android APK using **Bubblewrap** (Google's official TWA tool). You distribute the APK directly to your team — **no Google Play account needed**.

The build kit is in `/app/android/`:
```
twa-manifest.json   # Bubblewrap config — pre-filled for Smart WorkLog
build.sh            # One-command AAB + APK build script
```

**Build on your laptop** (requires JDK 17 + Node 18+):
```bash
cd /app/android
./build.sh
# Output:
#   app-release-signed.apk     ← send this to your team
#   android.keystore           ← KEEP THIS FOREVER (re-used for every update)
```

**Distribute** by:
- Hosting the APK on Google Drive / Dropbox / your file server → share the link
- WhatsApp / Slack the file directly
- QR code that links to the APK
- An optional `assetlinks.json` is already in `/app/frontend/public/.well-known/` — paste your SHA-256 fingerprint there if you want the address-bar hidden in fullscreen mode

**Update** by bumping `appVersionCode` in `twa-manifest.json`, re-running `./build.sh`, and re-sending the new APK. Users install over the old one (same keystore = no uninstall needed). **Web-only changes don't need a new APK** — the TWA loads the live URL.

Detailed guide: [`PLAYSTORE_UPLOAD.md`](./PLAYSTORE_UPLOAD.md) (the Play Store-specific sections are optional).

---

## Local development

### Prerequisites
- Python 3.11
- Node 20 + Yarn
- MongoDB 7 (local or Atlas)

### Backend
```bash
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env         # then fill in (JWT_SECRET: openssl rand -hex 32)
uvicorn server:app --reload --host 0.0.0.0 --port 8001
```

### Frontend
```bash
cd frontend
yarn install
cp .env.example .env   # REACT_APP_BACKEND_URL=http://localhost:8001
yarn start
```

Hot-reload is enabled for both.

### Tests
```bash
cd backend && pip install -r requirements.txt
pytest tests                 # in-process, in-memory MongoDB — no server needed
WORKLOG_E2E_URL=https://staging.example.com pytest tests/test_worklog_api.py   # optional live checks
```

---

## Environment & keys

**Templates**: [`backend/.env.example`](./backend/.env.example), [`frontend/.env.example`](./frontend/.env.example) — real values live only in the deployed `.env` files and your password manager, **never in git**.
**Reference + key rotation guide**: [`ENV_REFERENCE.md`](./ENV_REFERENCE.md), [`KEYS_AND_ENV.md`](./KEYS_AND_ENV.md)
**Security notes & incident checklist**: [`SECURITY.md`](./SECURITY.md)

Quick env recap:

| File                         | Required keys                                                                                                                  |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `/app/backend/.env`          | `MONGO_URL`, `DB_NAME`, `JWT_SECRET` (≥32 chars), `CORS_ORIGINS`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `MAKE_WEBHOOK_SECRET`, `PUBLIC_BASE_URL`, … |
| `/app/frontend/.env`         | `REACT_APP_BACKEND_URL`                                                                                                        |
| `/app/android/twa-manifest.json` | `host`, `fullScopeUrl`, `iconUrl` — for the APK build                                                                       |

---

## Migrating off Emergent

Smart WorkLog has **no Emergent-specific runtime dependencies** — attachment storage can use Emergent's API (`EMERGENT_LLM_KEY`) but works just as well with any S3-compatible bucket or a local folder. Everything else is plain FastAPI + React + MongoDB and runs anywhere.

Two migration paths:

- **[`VERCEL_DEPLOYMENT.md`](./VERCEL_DEPLOYMENT.md)** — Vercel (frontend) + Railway (backend) + MongoDB Atlas. **Free tier** for small teams, ~$5–10/month at scale. Total time ~90 min.
- **[`MIGRATION.md`](./MIGRATION.md)** — Self-hosted Ubuntu VPS (nginx + supervisord + MongoDB on the same box). Maximum ownership, ~1–2 hr.

TL;DR migration:
1. Provision a VPS (Ubuntu 22.04, ≥2 vCPU / 4 GB / 40 GB)
2. Install Node 20 + Python 3.11 + MongoDB 7 + nginx + certbot
3. `mongodump` from Emergent → `mongorestore` on the new VM
4. Clone the repo, paste env, `yarn build`, supervisor + nginx config
5. `certbot --nginx -d worklog.yourcompany.com` for free HTTPS
6. Re-point Telegram webhook + Make.com scenarios + Jira callback URL
7. Rebuild the Android APK with the new domain, re-distribute to team

ETA: **~1–2 hours**, including DNS propagation.

---

## Related docs

| Doc                                            | Purpose                                                                  |
| ---------------------------------------------- | ------------------------------------------------------------------------ |
| [`KEYS_AND_ENV.md`](./KEYS_AND_ENV.md)         | Every secret + where to obtain it, in one private file (do not commit)   |
| [`ENV_REFERENCE.md`](./ENV_REFERENCE.md)       | Per-variable reference + key rotation guide                              |
| [`DEPLOYMENT.md`](./DEPLOYMENT.md)             | Legacy: deploying on Emergent (only if you stay there)                   |
| [`docs/OPERATIONS.md`](./docs/OPERATIONS.md)   | Own hosting checklist: health checks, error tracking, backups            |
| [`docs/BILLING.md`](./docs/BILLING.md)         | Razorpay / Stripe setup, trials, read-only lock                          |
| [`docs/HELP.md`](./docs/HELP.md)               | Customer help guide (for people using a workspace)                       |
| [`docs/WHATSAPP.md`](./docs/WHATSAPP.md)       | WhatsApp Business setup (Meta Cloud API)                                 |
| [`docs/SSO.md`](./docs/SSO.md)                 | Google Workspace / Microsoft sign-in setup                               |
| [`docs/BRANDING.md`](./docs/BRANDING.md)       | Branding add-on: switching it on, subdomains                             |
| [`docs/PAYROLL.md`](./docs/PAYROLL.md)         | Payroll export: how numbers are worked out, Keka / greytHR / Tally       |
| [`docs/ONPREM.md`](./docs/ONPREM.md)           | Dedicated / on-premise install, backups, upgrades, maintenance outline   |
| [`docs/PLAY_STORE.md`](./docs/PLAY_STORE.md)   | Google Play listing, data safety, account deletion                       |
| [`docs/setup-kit/`](./docs/setup-kit/README.md) | One-day onboarding checklist + CSV templates                            |
| [`ROADMAP.md`](./ROADMAP.md)                   | 29-item development roadmap and status                                   |
| [`MIGRATION.md`](./MIGRATION.md)               | Step-by-step Emergent → self-hosted VPS playbook (Pattern C)             |
| [`VERCEL_DEPLOYMENT.md`](./VERCEL_DEPLOYMENT.md) | Step-by-step Vercel + Railway deployment + full Emergent removal       |
| [`PLAYSTORE_UPLOAD.md`](./PLAYSTORE_UPLOAD.md) | Android APK build kit + optional Play Store internal-testing walkthrough |
| [`memory/PRD.md`](./memory/PRD.md)             | Original product spec + phase backlog                                    |

---

## License

Proprietary — Smart WorkLog AI, built and owned by Bhargavi Badal. All rights reserved. See [`LICENSE`](./LICENSE).
