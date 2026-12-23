#!/usr/bin/env bash
# Smart WorkLog — dedicated / on-premise installer. Run on a Linux server with Docker:  ./install.sh
# Safe to run again: an existing .env (and its secrets) is kept.
set -euo pipefail
cd "$(dirname "$0")"

need() { command -v "$1" >/dev/null 2>&1 || { echo "Missing: $1 — $2"; exit 1; }; }
need docker "install Docker Engine: https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || { echo "Missing: docker compose plugin"; exit 1; }
need openssl "apt install openssl"

if [[ ! -f .env ]]; then
  read -rp "Address people will open (e.g. https://worklog.acme.internal): " URL
  URL="${URL%/}"
  [[ "$URL" =~ ^https?:// ]] || { echo "Start the address with https:// (or http:// for a trial)"; exit 1; }
  read -rp "Hour (UTC, 0-23) to send the HR daily digest [18]: " HOUR
  umask 077
  cat > .env <<ENV
# Written by install.sh on $(date -u +%F). Keep this file private; back it up with the database.
DB_NAME=smart_worklog
JWT_SECRET=$(openssl rand -hex 32)
MAKE_WEBHOOK_SECRET=$(openssl rand -hex 24)
TELEGRAM_WEBHOOK_SECRET=$(openssl rand -hex 24)
PUBLIC_BASE_URL=${URL}
FRONTEND_URL=${URL}
CORS_ORIGINS=${URL}
DIGEST_HOUR_UTC=${HOUR:-18}
SINGLE_COMPANY=true
DEMO_ENABLED=false
APP_ENV=production
# Optional — see backend/.env.example for every setting:
GEMINI_API_KEY=
TELEGRAM_BOT_TOKEN=
SENTRY_DSN=
ENV
  echo "Wrote .env"
fi

echo "Building and starting (first build takes several minutes)…"
docker compose up -d --build

echo -n "Waiting for the API"
for _ in $(seq 1 60); do
  if docker compose exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/api/health', timeout=3)" >/dev/null 2>&1; then
    echo " — ready."
    URL=$(grep '^FRONTEND_URL=' .env | cut -d= -f2-)
    cat <<MSG

Smart WorkLog is running on port ${WEB_PORT:-80}.
  1. Put your TLS proxy / load balancer in front of it, serving ${URL}
  2. Open ${URL}/login → "New company" to create the one workspace this server hosts
     (sign-up closes after that).
  3. Set its plan:   docker compose exec backend python manage.py list-companies
                     docker compose exec backend python manage.py set-plan <company_id> enterprise
  4. Nightly backup: add  ./backup.sh  to cron (see ONPREM.md).
MSG
    exit 0
  fi
  echo -n "."; sleep 5
done
echo; echo "The API didn't become healthy. Look at:  docker compose logs backend"; exit 1
