#!/usr/bin/env bash
# Nightly backup of the database and uploaded files.  Cron:  17 2 * * *  /opt/worklog/deploy/onprem/backup.sh
set -euo pipefail
umask 077  # backups hold everyone's data and the secrets
cd "$(dirname "$0")"
DIR="${BACKUP_DIR:-./backups}"; KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$DIR"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
DB=$(grep '^DB_NAME=' .env | cut -d= -f2-)
docker compose exec -T mongo mongodump --db="${DB:-smart_worklog}" --archive --gzip > "$DIR/db-$STAMP.archive.gz"
docker compose run --rm --no-deps -T --entrypoint tar worker -czf - -C /data files > "$DIR/files-$STAMP.tar.gz"
cp .env "$DIR/env-$STAMP" && chmod 600 "$DIR/env-$STAMP"
find "$DIR" -type f -mtime +"$KEEP_DAYS" -delete
echo "backup: $DIR/*-$STAMP*"
