#!/usr/bin/env bash
# Proves to Android that the app and the website belong together, so the app opens full-screen (no address bar).
#   ./assetlinks.sh <SHA-256 fingerprint> [<Play App Signing SHA-256>]
# Get the first from `bubblewrap fingerprint`, the second from Play Console → Setup → App signing.
# Writes frontend/public/.well-known/assetlinks.json; redeploy the frontend afterwards.
set -euo pipefail
cd "$(dirname "$0")"
[[ $# -ge 1 ]] || { echo "usage: $0 <sha256> [<play-signing-sha256>]"; exit 1; }
for f in "$@"; do [[ "$f" =~ ^([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}$ ]] || { echo "Not a SHA-256 fingerprint: $f"; exit 1; }; done
python3 - "$@" <<'PY'
import json, os, sys
pkg = json.load(open("twa-manifest.json"))["packageId"]
out = [{"relation": ["delegate_permission/common.handle_all_urls"],
        "target": {"namespace": "android_app", "package_name": pkg, "sha256_cert_fingerprints": [f.upper() for f in sys.argv[1:]]}}]
path = os.path.join("..", "frontend", "public", ".well-known", "assetlinks.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
json.dump(out, open(path, "w"), indent=2)
print(f"wrote {path} for {pkg}")
PY
