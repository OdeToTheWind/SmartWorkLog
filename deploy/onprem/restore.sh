#!/usr/bin/env bash
# Restore a backup made by backup.sh:  ./restore.sh backups/db-20260101T021700Z.archive.gz [backups/files-….tar.gz]
set -euo pipefail
cd "$(dirname "$0")"
[[ -f "${1:-}" ]] || { echo "usage: $0 <db-archive.gz> [files.tar.gz]"; exit 1; }
read -rp "This REPLACES the current data. Type RESTORE to go on: " ok; [[ "$ok" == RESTORE ]] || exit 1
DB=$(grep '^DB_NAME=' .env | cut -d= -f2-)
docker compose stop backend worker
docker compose exec -T mongo mongorestore --drop --nsInclude="${DB:-smart_worklog}.*" --archive --gzip < "$1"
if [[ -n "${2:-}" ]]; then docker compose run --rm --no-deps -T --entrypoint tar worker -xzf - -C /data < "$2"; fi
docker compose start backend worker
echo "restored"
