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

mkdir -p "$DATA_DIR" \
  "$CLIPS_BASE_DIR/podcast" "$CLIPS_BASE_DIR/minddecoded" "$CLIPS_BASE_DIR/founders" \
  "$CLIPS_BASE_DIR/football" "$CLIPS_BASE_DIR/streamers" \
  "$DOWNLOADS_DIR" \
  "$ROOT/dashboard/public/thumbnails"

# Seed runtime JSON onto the volume the first time the service boots.
for name in schedule.json queue.json state.json config.json; do
  if [ ! -f "$DATA_DIR/$name" ] && [ -f "$ROOT/dashboard/$name" ]; then
    cp "$ROOT/dashboard/$name" "$DATA_DIR/$name"
  fi
done

cd "$ROOT/dashboard"
exec node server.js
