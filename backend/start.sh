#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$REPO_ROOT/.venv/bin/python"
UI_DIR="${THUMBNAIL_UI_DIR:-$REPO_ROOT/../YT-Thumbnail-Search-ui}"
API_PORT=8000
UI_PORT=8080
API_PID=""
UI_PID=""

fail() {
  echo "$1" >&2
  exit 1
}

port_in_use() {
  local port="$1"
  python3 - "$port" <<'PY'
import socket
import sys

port = int(sys.argv[1])
sock = socket.socket()
sock.settimeout(0.3)
try:
    sock.connect(("127.0.0.1", port))
except OSError:
    sys.exit(1)
else:
    sys.exit(0)
finally:
    sock.close()
PY
}

cleanup() {
  trap - EXIT INT TERM
  local pid
  for pid in "$API_PID" "$UI_PID"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  # The UI server runs in a subshell, so also stop any remaining child processes.
  pkill -P $$ >/dev/null 2>&1 || true
  wait >/dev/null 2>&1 || true
}

trap cleanup EXIT
trap 'cleanup; exit 130' INT TERM

if [[ ! -x "$PYTHON" ]]; then
  fail "Missing virtualenv Python at $PYTHON. Create .venv in $REPO_ROOT and install the backend requirements."
fi

if [[ ! -d "$UI_DIR" ]]; then
  fail "UI folder not found at $UI_DIR. Create the worktree with: git worktree add ../YT-Thumbnail-Search-ui ui/search-page"
fi

if port_in_use "$API_PORT"; then
  fail "Port $API_PORT is already in use. Stop the process using it and try again."
fi

if port_in_use "$UI_PORT"; then
  fail "Port $UI_PORT is already in use. Stop the process using it and try again."
fi

cd "$REPO_ROOT"
"$PYTHON" -m thumbnail_search serve --port "$API_PORT" &
API_PID=$!

(
  cd "$UI_DIR"
  python3 -m http.server "$UI_PORT"
) &
UI_PID=$!

ready=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${API_PORT}/health" >/dev/null 2>&1; then
    ready=1
    break
  fi
  if ! kill -0 "$API_PID" 2>/dev/null; then
    fail "The API exited before /health responded."
  fi
  sleep 0.5
done

if [[ "$ready" -ne 1 ]]; then
  fail "Timed out waiting for http://127.0.0.1:${API_PORT}/health."
fi

URL="http://localhost:8080/?mode=live&api=http://localhost:8000"
echo "API is ready. Opening $URL"
if command -v open >/dev/null 2>&1; then
  open "$URL" >/dev/null 2>&1 || true
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$URL" >/dev/null 2>&1 || true
else
  echo "Open $URL in a browser."
fi

echo "Press Ctrl+C to stop the API and the UI server."
wait "$API_PID" "$UI_PID"
