#!/usr/bin/env bash
# Upgrade to the latest release: backs up first, then rebuilds and restarts.  ./upgrade.sh [git-tag-or-branch]
set -euo pipefail
cd "$(dirname "$0")"
./backup.sh
git -C ../.. fetch --tags origin
git -C ../.. checkout "${1:-main}"
git -C ../.. pull --ff-only || true
docker compose up -d --build
docker compose exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/api/health', timeout=5)" \
  && echo "upgrade done" || { echo "API not healthy — roll back with: git checkout <previous tag> && docker compose up -d --build, then ./restore.sh"; exit 1; }
