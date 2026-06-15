#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PATH="${CONFIG_PATH:-$ROOT_DIR/server/config.json}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8765}"
PROJECT_NAME="${PROJECT_NAME:-main}"
PROJECT_PATH="${PROJECT_PATH:-}"
CODEX_BIN="${CODEX_BIN:-codex}"
MAX_FILE_BYTES="${MAX_FILE_BYTES:-1048576}"
MAX_TASK_OUTPUT_BYTES="${MAX_TASK_OUTPUT_BYTES:-200000}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required." >&2
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "Error: git is required." >&2
  exit 1
fi

if ! command -v "$CODEX_BIN" >/dev/null 2>&1; then
  echo "Error: Codex CLI was not found: $CODEX_BIN" >&2
  echo "Install and login to Codex CLI first, or set CODEX_BIN=/path/to/codex." >&2
  exit 1
fi

if [[ -z "$PROJECT_PATH" ]]; then
  PROJECT_PATH="$(pwd)"
fi

PROJECT_PATH="$(python3 - "$PROJECT_PATH" <<'PY'
import sys
from pathlib import Path

print(Path(sys.argv[1]).expanduser().resolve())
PY
)"

if [[ ! -d "$PROJECT_PATH" ]]; then
  echo "Error: PROJECT_PATH does not exist or is not a directory: $PROJECT_PATH" >&2
  exit 1
fi

TOKEN="${TOKEN:-}"
if [[ -z "$TOKEN" ]]; then
  TOKEN="$(python3 - <<'PY'
import secrets

print(secrets.token_urlsafe(32))
PY
)"
fi

export CONFIG_PATH HOST PORT PROJECT_NAME PROJECT_PATH CODEX_BIN MAX_FILE_BYTES MAX_TASK_OUTPUT_BYTES TOKEN

python3 - <<'PY'
import json
import os
from pathlib import Path

config_path = Path(os.environ["CONFIG_PATH"]).expanduser().resolve()
config_path.parent.mkdir(parents=True, exist_ok=True)
config = {
    "host": os.environ["HOST"],
    "port": int(os.environ["PORT"]),
    "token": os.environ["TOKEN"],
    "codex_bin": os.environ["CODEX_BIN"],
    "max_file_bytes": int(os.environ["MAX_FILE_BYTES"]),
    "max_task_output_bytes": int(os.environ["MAX_TASK_OUTPUT_BYTES"]),
    "projects": {
        os.environ["PROJECT_NAME"]: os.environ["PROJECT_PATH"],
    },
}
config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

echo "Codex Remote is starting."
echo "Project: $PROJECT_NAME -> $PROJECT_PATH"
echo "Config:  $CONFIG_PATH"
echo "Token:   $TOKEN"
echo "URL:     http://127.0.0.1:$PORT"
echo
echo "For another device on the same network, open http://<server-ip>:$PORT and enter the token above."
echo "Press Ctrl+C to stop."
echo

exec python3 "$ROOT_DIR/server/codex_remote_server.py" --config "$CONFIG_PATH"
