#!/usr/bin/env bash
# Retries clips whose Instagram Reels publish failed.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SCHEDULE="${DATA_DIR:-$ROOT/dashboard}/schedule.json"
BASE_URL="${DASHBOARD_URL:-http://localhost:3000}"

python3 - "$SCHEDULE" "$BASE_URL" <<'PY'
import json, sys, time, urllib.request

schedule_path, base = sys.argv[1], sys.argv[2].rstrip("/")
with open(schedule_path) as f:
    schedule = json.load(f)

failed = [fn for fn, entry in schedule.items() if entry.get("bufferStatus") == "failed"]
if not failed:
    print("No failed Instagram posts found.")
    sys.exit(0)

for filename in failed:
    print(f"Retrying Instagram: {filename}")
    req = urllib.request.Request(
        f"{base}/api/upload/instagram",
        data=json.dumps({"filename": filename}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            print(" ", resp.read().decode())
    except Exception as exc:
        print(f"  Failed: {exc}")
    time.sleep(8)

print("Done.")
PY
