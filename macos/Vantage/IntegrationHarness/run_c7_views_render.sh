#!/usr/bin/env bash
# C7 native-acceptance renderer: render every campaign-relevant native screen
# offscreen against ONE real backend on a scratch home, saving a PNG per view
# under build/artifacts/c7-native/.
#
#   run_c7_views_render.sh [out-dir]
#
# What this proves: the real SwiftUI Sources compile and draw a non-blank PNG
# against a real backend (L2 of the acceptance ladder). It does NOT click
# anything and is not an interaction test — see run_c7_interactions.sh for the
# action -> service -> backend boundary.
#
# Safety: the backend is started on an OS-assigned ephemeral port (asserted
# != 8765) with a scratch JARVIS_HOME, seeded only through real routes, and
# killed by a trap on every exit path. Nothing in ~/.jarvis-forge is touched.
#
# Exit codes: 0 every view rendered; 1 at least one view failed; 2 python
# unavailable (nothing was run).
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$(cd "$DIR/.." && pwd)"
REPO="$(cd "$APP/../.." && pwd)"
OUTDIR="${1:-$REPO/build/artifacts/c7-native}"
mkdir -p "$OUTDIR"

TMP="$(mktemp -d)"
SEEDER=""
cleanup() {
  touch "$TMP/stop" 2>/dev/null || true
  if [ -n "$SEEDER" ] && kill -0 "$SEEDER" 2>/dev/null; then
    kill "$SEEDER" 2>/dev/null || true
    wait "$SEEDER" 2>/dev/null || true
  fi
  if [ -f "$TMP/port" ]; then
    lsof -ti ":$(cat "$TMP/port")" 2>/dev/null | xargs -r kill -9 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

PY="${PYTHON:-$REPO/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  echo "SKIP  no python at $PY — renders were NOT run"
  exit 2
fi

# 1. The backend: a real uvicorn on a scratch home, seeded through its routes.
#    The seeder stays alive until $TMP/stop appears — bash feeds the heredoc
#    through a pipe, so without this the interpreter would see EOF and the
#    atexit handler would stop the server before the renderer connects.
"$PY" - "$TMP" "$REPO" <<'PYEOF' &
import json, os, sys, time, urllib.request
from pathlib import Path
os.chdir(sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[2]) / "tests"))
from isolated_server import start_server, stop_server, session_token
home = Path(sys.argv[1])
srv = start_server(home)
base = srv["base"]
Path(sys.argv[1], "port").write_text(str(srv["port"]))
Path(sys.argv[1], "token").write_text(session_token(base))
tok = Path(sys.argv[1], "token").read_text()

def post(path, body):
    req = urllib.request.Request(base + path, method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-JARVIS-Token": tok})
    return urllib.request.urlopen(req).read()

# Populated states, via the real routes only.
for title, prio in (("Finish the acceptance report", "urgent"),
                    ("Review the design doc", "high"),
                    ("Book the demo", "normal")):
    post("/planner/tasks", {"title": title, "priority": prio})
# A conversation, so Home's "continue" row and the sidebar have real content.
post("/command", {"text": "what is the battery", "source": "seed", "session_id": "c7-render"})
# A paper, so the Research library is not an empty shelf.
post("/papers", {"title": "Attention Is All You Need", "authors": "Vaswani et al.",
                 "year": 2017})
# A pending confirmation, so the Approvals screen draws a real card. This parks
# a consequential write; the render never answers it.
post("/command", {"text": "create a file called c7-render-probe.txt containing: render only",
                  "source": "seed", "session_id": "c7-render"})
Path(sys.argv[1], "ready").write_text("1")
Path(sys.argv[1], "srv_pid").write_text(str(srv["process"].pid))
stop = Path(sys.argv[1], "stop")
deadline = time.time() + 600
while not stop.exists() and time.time() < deadline:
    time.sleep(0.2)
stop_server(srv)
PYEOF
SEEDER=$!

for _ in $(seq 1 160); do [ -f "$TMP/ready" ] && break; sleep 0.25; done
if [ ! -f "$TMP/ready" ]; then
  echo "FAIL: scratch backend did not start"
  exit 1
fi
PORT="$(cat "$TMP/port")"
TOKEN="$(cat "$TMP/token")"
if [ "$PORT" = "8765" ]; then echo "FAIL: OS handed out the production port; retry" >&2; exit 1; fi

# 2. Compile once against the whole of Sources/ (build_render.sh excludes only
#    the @main entry point), then invoke the binary per view.
cp "$DIR/render_c7_views.swift" "$TMP/main.swift"
"$DIR/build_render.sh" "$TMP/main.swift" "$TMP/render" || { echo "FAIL: renderer did not compile"; exit 1; }

mkdir -p "$TMP/home"
printf "%s" "$TOKEN" > "$TMP/home/api_token"

# 3. One process per view. Each exits non-zero on blank/encode/write failure;
#    the loop records every verdict and fails the whole run if any view failed.
VIEWS=(home ai-workspace conversations developer-studio mission-center approvals
       voice-operator anywhere create-studio research devices connections settings
       owner-acceptance data-studio interop)
FAILED=0
for view in "${VIEWS[@]}"; do
  OUT="$OUTDIR/$view.png"
  rm -f "$OUT"
  if JARVIS_BACKEND_PORT="$PORT" JARVIS_HOME="$TMP/home" \
       "$TMP/render" "$OUT" "$view" </dev/null; then
    : # the renderer prints its own "wrote ..." line
  else
    echo "FAIL  $view  (renderer exit $?)"
    FAILED=$((FAILED + 1))
  fi
done

if [ "$FAILED" -ne 0 ]; then
  echo "===== $FAILED VIEW RENDER(S) FAILED ====="
  exit 1
fi
echo "===== ALL VIEW RENDERS PASSED ====="
