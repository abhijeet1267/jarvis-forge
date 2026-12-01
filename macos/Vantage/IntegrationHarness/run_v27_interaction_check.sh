#!/usr/bin/env bash
# Run the V27 native-interaction check against a throwaway REAL backend.
#
# What it proves: a button's action reaches the service it is wired to, and the
# service reaches the backend -- not merely that the button is drawn. It
# instantiates the REAL ConversationService and APIClient objects a view uses
# and invokes the exact call each button's closure invokes (Send ->
# ConversationService.send -> POST /command; Approve ->
# APIClient.resolveConfirmation -> POST /confirm/{id}; "I've seen this" ->
# POST /attention/ack), then asserts on the real backend effect of each.
#
# This is NOT a GUI click. The process has no Accessibility/Screen Recording
# grant and must not take one, so AXUIElementPerformAction and synthetic CGEvent
# clicks are unavailable and unused. The boundary proved here is action ->
# service -> backend, which is the part that can break.
#
# The backend is started on a free ephemeral port with a scratch JARVIS_HOME and
# a scratch file workspace, and only that backend is killed afterwards. The
# production port 8765 is never used; the check binary itself also refuses to
# run unless JARVIS_BACKEND_PORT is set to a non-8765 port.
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
  rm -rf "$TMP"
}
trap cleanup EXIT

PY="${PYTHON:-$REPO/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  echo "SKIP  no python at $PY — interaction check was NOT RUN"
  exit 0
fi

# A free ephemeral port from the OS. Never a fixed number, and asserted != 8765.
PORT="$("$PY" - <<'PYEOF'
import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()
PYEOF
)"
if [ "$PORT" = "8765" ]; then echo "FAIL: OS handed out the production port; retry" >&2; exit 1; fi

# Compile against the whole of Sources/ (the same glob build_render.sh uses),
# supplying top-level code as main.swift.
cp "$DIR/render_v27_interaction_check.swift" "$TMP/main.swift"
"$DIR/build_render.sh" "$TMP/main.swift" "$TMP/interaction_check"

# Start the real backend on the scratch home. run.py mints api_token into
# JARVIS_HOME/api_token, which is exactly where APIClient.shared reads it.
mkdir -p "$TMP/home" "$TMP/ws"
# `exec` replaces this subshell with the python process, so $! is the server's
# own pid and cleanup kills the server -- not a wrapper that leaves it running.
# (Without `exec`, $! is the subshell and the python child survives cleanup;
# measured: two backends leaked and had to be killed by hand.)
( cd "$REPO" && exec env JARVIS_HOME="$TMP/home" JARVIS_FILE_WORKSPACE="$TMP/ws" \
    JARVIS_LOG_LEVEL=WARNING \
    "$PY" run.py serve --port "$PORT" --host 127.0.0.1 ) > "$TMP/backend.log" 2>&1 &
BACKEND_PID=$!

# Wait for the server to answer its unauthenticated '/', or for the token file.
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
JARVIS_BACKEND_PORT="$PORT" JARVIS_HOME="$TMP/home" "$TMP/interaction_check"
CODE=$?
set -e

exit "$CODE"