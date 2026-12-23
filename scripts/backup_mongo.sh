#!/usr/bin/env bash
# Daily MongoDB backup. Run from cron / a scheduled job, e.g.
#   17 2 * * *  MONGO_URL=... BACKUP_DIR=/var/backups/worklog /opt/worklog/scripts/backup_mongo.sh
# Optional off-site copy: set BACKUP_S3_URI=s3://bucket/prefix (needs the aws CLI and credentials).
set -euo pipefail
: "${MONGO_URL:?set MONGO_URL}"
DB_NAME="${DB_NAME:-smart_worklog}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/${DB_NAME}-${STAMP}.archive.gz"
mongodump --uri="$MONGO_URL" --db="$DB_NAME" --archive="$FILE" --gzip
echo "backup written: $FILE ($(du -h "$FILE" | cut -f1))"
if [ -n "${BACKUP_S3_URI:-}" ]; then
  aws s3 cp "$FILE" "${BACKUP_S3_URI%/}/$(basename "$FILE")"
fi
find "$BACKUP_DIR" -name "${DB_NAME}-*.archive.gz" -mtime +"$KEEP_DAYS" -delete
