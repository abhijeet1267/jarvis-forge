#!/usr/bin/env bash
# Run the Services selected-text capture check against a throwaway REAL backend.
#
# What it proves: a selection handed to the app via the Services menu path reaches
# /context/transform and a real model, with a real effect asserted.
#
# The backend needs a model configured to exercise a real transform: export
# JARVIS_LLM_BASE_URL / JARVIS_LLM_MODEL / JARVIS_LLM_API_KEY (or a scratch
# profile's llm.env). Without a model the check fails at the transform with the
# backend's honest refusal — capture still worked, no model was reachable.
#
# The backend is a scratch JARVIS_HOME on an OS-assigned ephemeral port
# (asserted != 8765), killed by a trap on every exit path. The binary itself
# also refuses any port but an explicit non-8765 one.
#
# Exit codes: 0 all checks passed; 1 a check failed; 2 python unavailable.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$(cd "$DIR/.." && pwd)"
REPO="$(cd "$APP/../.." && pwd)"
TMP="$(mktemp -d)"

BACKEND_PID=""
cleanup() {
  if [ -n "$BACKEND_PID" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  if [ -f "$TMP/port" ]; then
    lsof -ti ":$(cat "$TMP/port")" 2>/dev/null | xargs -r kill -9 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

PY="${PYTHON:-$REPO/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  echo "SKIP  no python at $PY — interaction checks were NOT RUN"
  exit 2
fi

PORT="$("$PY" - <<'PYEOF'
import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()
PYEOF
)"
if [ "$PORT" = "8765" ]; then echo "FAIL: OS handed out the production port; retry" >&2; exit 1; fi
printf "%s" "$PORT" > "$TMP/port"

cp "$DIR/services_capture_check.swift" "$TMP/main.swift"
"$DIR/build_render.sh" "$TMP/main.swift" "$TMP/services_check"

mkdir -p "$TMP/home" "$TMP/ws"
# `exec` so $! is the server's own pid -- otherwise cleanup kills a wrapper and
# the python child survives (measured in the v27 runner).
( cd "$REPO" && exec env JARVIS_HOME="$TMP/home" JARVIS_FILE_WORKSPACE="$TMP/ws" \
    JARVIS_LOG_LEVEL=WARNING \
    "$PY" run.py serve --port "$PORT" --host 127.0.0.1 ) > "$TMP/backend.log" 2>&1 &
BACKEND_PID=$!

ready=0
for _ in $(seq 1 120); do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then break; fi
  if [ -s "$TMP/home/api_token" ] && \
     "$PY" - "$PORT" <<'PYEOF' 2>/dev/null
import sys, urllib.request
port = sys.argv[1]
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
PYEOF
  then ready=1; break; fi
  sleep 0.25
done

if [ "$ready" != "1" ]; then
  echo "FAIL: throwaway backend did not come up on $PORT"
  echo "--- backend log ---"; tail -30 "$TMP/backend.log" 2>/dev/null || true
  exit 1
fi

echo "backend up on $PORT  (home $TMP/home)"
echo ""

set +e
JARVIS_BACKEND_PORT="$PORT" JARVIS_HOME="$TMP/home" "$TMP/services_check"
CODE=$?
set -e
exit "$CODE"
