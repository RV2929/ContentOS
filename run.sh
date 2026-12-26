#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Load API key and other local config without requiring a restart of the shell.
if [ -f "$SCRIPT_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$SCRIPT_DIR/.env"
  set +a
fi

if [ -n "${CONTENTOS_PYTHON:-}" ]; then
  PYTHON="$CONTENTOS_PYTHON"
elif [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
  PYTHON="$SCRIPT_DIR/venv/bin/python"
else
  PYTHON="python3"
fi

exec "$PYTHON" "$SCRIPT_DIR/contentos.py" "$@"
