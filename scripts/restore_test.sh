#!/usr/bin/env bash
# Proves the newest backup can be restored: loads it into a throw-away database and counts documents.
# A backup is only "tested" once this passes — run it weekly (and after any schema change).
#   MONGO_URL=... BACKUP_DIR=/var/backups/worklog ./scripts/restore_test.sh
set -euo pipefail
: "${MONGO_URL:?set MONGO_URL}"
DB_NAME="${DB_NAME:-smart_worklog}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
LATEST="$(ls -1t "$BACKUP_DIR"/${DB_NAME}-*.archive.gz | head -1)"
TEST_DB="${DB_NAME}_restore_test"
mongorestore --uri="$MONGO_URL" --archive="$LATEST" --gzip --drop \
  --nsFrom="${DB_NAME}.*" --nsTo="${TEST_DB}.*"
mongosh "$MONGO_URL" --quiet --eval "
  const d = db.getSiblingDB('$TEST_DB');
  const users = d.users.countDocuments(), companies = d.companies.countDocuments();
  print('restored from $LATEST: companies=' + companies + ' users=' + users);
  if (companies < 1) { print('RESTORE TEST FAILED'); quit(1); }
  d.dropDatabase();"
