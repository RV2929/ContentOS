#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"

export DATA_DIR="${DATA_DIR:-${RAILWAY_VOLUME_MOUNT_PATH:-$ROOT/dashboard}}"
export CLIPS_BASE_DIR="${CLIPS_BASE_DIR:-$DATA_DIR/clips}"
export DOWNLOADS_DIR="${DOWNLOADS_DIR:-$DATA_DIR/downloads}"

if [ -n "${RAILWAY_PUBLIC_DOMAIN:-}" ]; then
  export PUBLIC_URL="${PUBLIC_URL:-https://${RAILWAY_PUBLIC_DOMAIN}}"
  export VIDEO_BASE_URL="${VIDEO_BASE_URL:-https://${RAILWAY_PUBLIC_DOMAIN}}"
fi

# A completely full volume must not prevent boot. Directory creation and
# leftover download cleanup are best-effort so Node can still listen.
mkdir -p "$DATA_DIR" \
  "$CLIPS_BASE_DIR/podcast" "$CLIPS_BASE_DIR/minddecoded" "$CLIPS_BASE_DIR/founders" \
  "$CLIPS_BASE_DIR/football" "$CLIPS_BASE_DIR/streamers" "$CLIPS_BASE_DIR/tiktok" \
  "$DOWNLOADS_DIR" "$DOWNLOADS_DIR/tiktok" \
  "$ROOT/dashboard/public/thumbnails" || true

# Source downloads are unused at boot. Removing leftovers, including partial
# and interrupted files, is the fastest way to recover from a full disk.
if [ -d "$DOWNLOADS_DIR" ]; then
  find "$DOWNLOADS_DIR" -type f \( \
    -name '*.mp4' -o -name '*.m4a' -o -name '*.webm' -o -name '*.mkv' -o -name '*.mov' \
    -o -name '*.part' -o -name '*.ytdl' -o -name '*.temp' -o -name '*.wav' \
    -o -name '*.transcript.json' -o -name '*.transcript.partial.json' -o -name '*.clips.json' \
    -o -name '*.f*.*' \
  \) ! -iname '*cookie*' ! -iname '*token*' ! -iname '*credential*' -delete 2>/dev/null || true
fi
if [ -d "$DATA_DIR" ]; then
  find "$DATA_DIR" -maxdepth 1 -type f -name '.*.tmp' -delete 2>/dev/null || true
fi

# Seed runtime JSON onto the volume the first time the service boots.
for name in schedule.json queue.json state.json config.json; do
  if [ ! -f "$DATA_DIR/$name" ] && [ -f "$ROOT/dashboard/$name" ]; then
    cp "$ROOT/dashboard/$name" "$DATA_DIR/$name" || true
  fi
done

cd "$ROOT/dashboard"
exec node server.js
