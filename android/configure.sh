#!/usr/bin/env bash
# Point the Android app at your own address before building:  ./configure.sh https://app.your-domain.com com.yourco.worklog
# Rewrites twa-manifest.json (host, start/scope URLs, icons, package id). Run once; commit the result.
set -euo pipefail
cd "$(dirname "$0")"
URL="${1:?usage: $0 https://app.your-domain.com [package.id]}"; URL="${URL%/}"
PKG="${2:-}"
[[ "$URL" =~ ^https://[a-z0-9.-]+$ ]] || { echo "Give the https address only, e.g. https://app.example.com"; exit 1; }
[[ -z "$PKG" || "$PKG" =~ ^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$ ]] || { echo "Package id looks like com.yourco.worklog"; exit 1; }
python3 - "$URL" "$PKG" <<'PY'
import json, sys
url, pkg = sys.argv[1], sys.argv[2]
host = url.split("://", 1)[1]
m = json.load(open("twa-manifest.json"))
old = "https://" + m["host"]
m["host"] = host
if pkg:
    m["packageId"] = pkg
def fix(v):
    return v.replace(old, url) if isinstance(v, str) else v
for k in ("iconUrl", "maskableIconUrl", "monochromeIconUrl", "fullScopeUrl", "webManifestUrl"):
    if k in m:
        m[k] = fix(m[k])
for s in m.get("shortcuts", []):
    s["chosenIconUrl"] = fix(s["chosenIconUrl"])
m.setdefault("fallbackType", "customtabs")
json.dump(m, open("twa-manifest.json", "w"), indent=2)
print(f"twa-manifest.json now points at {url} (package {m['packageId']})")
PY
