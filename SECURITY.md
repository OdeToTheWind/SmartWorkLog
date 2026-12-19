# Security notes

## ⚠ Incident: secrets were committed to this public repository

Until the `magical_works` branch, `KEYS_AND_ENV.md`, `ENV_REFERENCE.md`, `README.md` and `DEPLOYMENT.md`
contained live credentials. They are still readable in the git history of `main` (first added in commit `573ec13`)
and in any fork or clone, so **removing them from the files does not make them secret again.**

Rotate every one of them (owner action — this cannot be done from the code):

| Secret | Where to rotate |
| --- | --- |
| `JWT_SECRET` | Generate a new one: `openssl rand -hex 32`. The backend now **refuses to start** with the leaked value or anything shorter than 32 chars. All users must sign in again. |
| `GEMINI_API_KEY` | Google AI Studio → API keys → delete the old key, create a new one. Check billing for abuse. |
| `TELEGRAM_BOT_TOKEN` | @BotFather → `/mybots` → your bot → API Token → **Revoke current token**. |
| `EMERGENT_LLM_KEY` | Emergent dashboard → Profile → Universal Key → regenerate. |
| `MAKE_WEBHOOK_SECRET` | `openssl rand -hex 24`, then update both Make.com scenarios (send it as the `X-Make-Secret` header). |
| User passwords listed in the docs | Change the password of every account that appeared in the docs, and on any other site where the same password is used. |

Optional, after rotating: rewrite history to drop the files (e.g. `git filter-repo --path KEYS_AND_ENV.md --invert-paths`),
force-push and ask collaborators to re-clone. This is cosmetic once the keys are rotated — forks and caches keep the old copies.

## What the `magical_works` branch hardened

**Authentication**
- Every request re-loads the user from the database: deactivated users are locked out at once, role changes apply immediately.
- Tokens carry a `token_version`; changing your password or email revokes all other sessions. Token lifetime 30 → 7 days.
- Login is case-insensitive on email and rate-limited (10 failures / 15 min per email+IP).
- Minimum password length 8 everywhere (register, create user, bulk import, change password).
- Bulk-import temp passwords are random, no longer derived from the person's name.

**Authorisation / tenant isolation**
- HR can no longer grant the `super_admin` role; nobody can change their own role or deactivate themselves.
- `team_id` / `supervisor_id` / `shared_with_user_ids` must belong to the caller's company.
- Supervisors only see and manage their own reports' tasks, leave, daily updates, files and SLA stats; they cannot approve their own leave.
- Developers only manage technical tasks of their own team; `GET /tasks/{id}` checks visibility.
- Daily updates can only complete tasks that belong to (or are shared with) the author.
- "Sacrificed" tasks in a priority change must be active tasks of the same assignee that the caller may manage.
- Employees / team members / developers see only audit entries about themselves.
- `/admin/run-weekly-pdf-now` only builds the caller's company report (it used to run for, and leak the names of, every tenant).

**Integrations**
- Telegram webhook requires Telegram's secret-token header; group chats are ignored; a Telegram account can be linked to one user only.
- Cron endpoints are disabled until `MAKE_WEBHOOK_SECRET` is set, accept the secret as a header, and compare in constant time.
- File uploads are checked by content (magic bytes), not just extension; files are served with `nosniff` + a sandboxing CSP and are only visible to people who may see the owner / task.
- GDPR purge now deletes attachment objects from storage and removes dangling references.
- CORS no longer allows credentials; restrict `CORS_ORIGINS` to your frontend origin in production.

**Frontend**
- The service worker no longer caches `/api/*` responses (previously any later user of the device could read them offline); logout clears all caches.
- Removed third-party tracking from `public/index.html`: a PostHog snippet (Emergent's project key, with session recording that could capture what users type) and Emergent's injected `emergent-main.js` script and badge.

**AI features (Jarvis / autopilot)**
- The AI never changes data by itself: writes are stored as proposed actions and run only after a person approves, with the approver's own permissions (so a prompt-injected request cannot exceed what the approver could do by hand). Approval is an atomic claim; actions expire after 7 days.
- Log-time and leave proposals can only be approved by the person they belong to.
- Jarvis tools are scoped to what the caller may already see; employees see only their own non-sensitive autopilot insights (burnout risk is visible to managers only).
- Per-workspace daily AI quotas; CSV exports are protected against spreadsheet formula injection.

## Reporting a vulnerability
Please open a private security advisory on GitHub rather than a public issue.
