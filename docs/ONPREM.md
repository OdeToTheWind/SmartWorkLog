# Dedicated and on-premise package

For customers who want Smart WorkLog on their own server or a server dedicated to them. Everything runs in Docker:
MongoDB, the API, the scheduled-jobs worker and the web app (nginx, which also forwards `/api`, so the app and API share
one address).

Files: `deploy/onprem/` — `docker-compose.yml`, two Dockerfiles, `nginx.conf`, `install.sh`, `backup.sh`,
`restore.sh`, `upgrade.sh`.

## Server
- Linux with Docker Engine 24+ and the compose plugin; 2 vCPU, 4 GB RAM, 40 GB disk handles ~300 people.
- A DNS name and a TLS certificate. Put your existing reverse proxy / load balancer in front (it terminates HTTPS and
  forwards to the server's port 80, or `WEB_PORT`).
- Outbound internet is only needed for optional features: AI (Gemini), Telegram, WhatsApp, SSO, calendar links.

## Install
```
git clone <your copy of the repository> /opt/worklog
cd /opt/worklog/deploy/onprem
./install.sh
```
It asks for the address and the digest hour, writes `.env` with fresh random secrets, builds and starts everything
and waits until the API is healthy. Then:
1. Open the address → **New company** to create the workspace. Sign-up closes after that (`SINGLE_COMPANY=true`).
2. Set the plan: `docker compose exec backend python manage.py list-companies`, then
   `docker compose exec backend python manage.py set-plan <company_id> enterprise`.
3. Optional settings (AI key, Telegram, SSO, WhatsApp…) go in `.env` — see `backend/.env.example` — then
   `docker compose up -d`.

## Backups
`./backup.sh` writes the database, uploaded files and `.env` to `./backups` (or `BACKUP_DIR`), keeping 14 days
(`KEEP_DAYS`). Run it nightly from cron and copy `backups/` off the server:
```
17 2 * * *  /opt/worklog/deploy/onprem/backup.sh >> /var/log/worklog-backup.log 2>&1
```
Restore: `./restore.sh backups/db-<stamp>.archive.gz backups/files-<stamp>.tar.gz` (asks you to type RESTORE).
Test a restore at least every quarter.

## Upgrades
`./upgrade.sh v2.3.0` (or a branch) takes a backup, checks out that version, rebuilds and restarts, and checks health.
If the API isn't healthy it prints how to roll back.

## What was tested
The stack was built and started with this compose file; health, the single-workspace lock, the web app through nginx,
the worker's scheduled jobs and a backup → change → restore round trip all worked. TLS termination and your proxy
are site-specific and not covered.

## Maintenance contract (owner to finalise with a lawyer)
A starting outline for the dedicated / on-prem offer (pricing in the sales plan: setup ₹15k–50k, Enterprise from
₹3 lakh a year):

| | Standard | Priority |
|---|---|---|
| Updates | Quarterly release + security fixes within 7 days | Monthly release + security fixes within 48 h |
| Who upgrades | Customer runs `upgrade.sh` with our notes | We upgrade in an agreed window (remote access) |
| Support hours | Mon–Fri, 10:00–18:00 IST, email | Mon–Sat, 09:00–21:00 IST, email + phone |
| First response | 1 working day | 4 hours (P1: 1 hour) |
| Backups | Customer runs and stores them | We check them monthly and do a test restore each quarter |
| Health check | — | Monthly report (disk, backups, errors, version) |

Spell out in the contract: the customer owns the server, the data and its backups; our access is only what they
grant, logged, for the agreed work; what counts as P1 (nobody can sign in / data loss); and that changes to the
code by the customer void support for the parts changed.
