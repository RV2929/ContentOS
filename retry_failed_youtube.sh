#!/usr/bin/env bash
# Retries failed YouTube uploads, routing each clip to its own channel account.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SCHEDULE="${DATA_DIR:-$ROOT/dashboard}/schedule.json"
BASE_URL="${DASHBOARD_URL:-http://localhost:3000}"

if [ ! -f "$SCHEDULE" ]; then
  echo "No schedule file at $SCHEDULE"
  exit 1
fi

python3 - "$SCHEDULE" "$BASE_URL" <<'PY'
import json, sys, time, urllib.request

schedule_path, base = sys.argv[1], sys.argv[2].rstrip("/")
CHANNEL_ACCOUNT_MAP = {
    "podcast": "yo-1782235160731",
    "minddecoded": "yo-1783518807860",
    "football": "yo-1783518807860",
    "founders": "yo-1783880594361",
    "streamers": "yo-1783880594361",
}

def normalize(channel):
    if channel in ("minddecoded", "football"):
        return "minddecoded"
    if channel in ("founders", "streamers"):
        return "founders"
    return "podcast"

with open(schedule_path) as f:
    schedule = json.load(f)

failed = [
    (fn, entry) for fn, entry in schedule.items()
    if entry.get("status") == "failed"
    and "exceeded the number of videos they may upload" not in (entry.get("error") or "")
]

if not failed:
    print("No failed YouTube uploads to retry.")
    sys.exit(0)

for filename, entry in failed:
    channel = normalize(entry.get("channel"))
    account_id = entry.get("accountId") or CHANNEL_ACCOUNT_MAP[channel]
    payload = json.dumps({
        "filename": filename,
        "title": entry.get("title") or "",
        "description": entry.get("description") or "",
        "visibility": entry.get("visibility") or "public",
        "accountId": account_id,
    }).encode()
    print(f"Retrying {filename} on {channel} / {account_id}")
    req = urllib.request.Request(
        f"{base}/api/upload/youtube",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            job = json.loads(resp.read().decode())
    except Exception as exc:
        print(f"  Failed to start job: {exc}")
        continue
    job_id = job.get("jobId")
    if not job_id:
        print(f"  Failed to start job: {job}")
        continue
    for _ in range(60):
        time.sleep(3)
        try:
            with urllib.request.urlopen(f"{base}/api/upload-progress/{job_id}", timeout=15) as resp:
                lines = resp.read().decode().splitlines()
        except Exception:
            continue
        last = ""
        for line in lines:
            if line.startswith("data: "):
                last = line[6:]
        if not last:
            continue
        status = json.loads(last).get("status")
        if status in ("complete", "error"):
            print(f"  Result: {status}")
            break
    time.sleep(20)

print("Done.")
PY
