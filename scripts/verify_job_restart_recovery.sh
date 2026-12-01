#!/bin/bash
# G06: does a job left `running` by a killed process get repaired on restart?
#
# The unit tests exercise `reconcile_after_restart()` directly. That is not a
# restart: the question is whether the repair actually runs, against a real
# database, when the process it repairs for is genuinely gone. This drives it
# end to end --
#
#   1. seed a `running` job whose second step is still pending,
#   2. start the PACKAGED app on a disposable profile, point at that database,
#   3. let startup run, then ask what the job reports.
#
# It uses the bundle's own binary, its own bundled interpreter and its own
# `run.py`, so what is proven is the behaviour of the shipped thing.
set -u

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="$PROJECT_DIR/Vantage.app"
BIN="$APP/Contents/MacOS/Vantage"
PROFILE="$PROJECT_DIR/build/artifacts/g06-profile"
# Port 8798 -- deliberately not 8799 (packaged acceptance) or 8765 (production),
# so this run cannot attach to or disturb either.
PORT=8798
OUT="$PROJECT_DIR/build/artifacts/g06/restart.log"
mkdir -p "$(dirname "$OUT")"
: > "$OUT"

fail() { echo "FAIL: $*" | tee -a "$OUT"; exit 1; }
say()  { echo "$*" | tee -a "$OUT"; }

[ -x "$BIN" ] || fail "no packaged binary; assemble the bundle first"
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    fail "port $PORT held; refusing to attach"
fi

rm -rf "$PROFILE"
mkdir -p "$PROFILE"
say "profile: $PROFILE (fresh)"

# --- 1. Seed a job that a crashed process would leave behind ----------------
# Written with the CURRENT code so the schema is the real one; only the job's
# state is forged, which is exactly what a crash mid-flight leaves.
#
# The exit code is captured from PYTHON, not from `tee`: piping a heredoc
# through `tee` replaces the status with tee's own success, which is how an
# earlier revision of this script printed PASS directly under a traceback.
JARVIS_HOME="$PROFILE" "$PROJECT_DIR/.venv/bin/python" - "$PROFILE" >"$OUT.seed" 2>&1 <<'PY'
import sys
from pathlib import Path
from jarvis.db.database import get_db
from jarvis.core.tasks import TaskManager
from jarvis.core.models import ActionStatus

home = Path(sys.argv[1])
db = get_db()                      # honours JARVIS_HOME, runs its DDL once
tasks = TaskManager()
job = tasks.create("crash-left job", steps=["first step", "second step"]).job_id
tasks.update_step(job, "first step", ActionStatus.SUCCEEDED,
                  detail="ran before the crash", seq=0)
# Deliberately do NOT touch step 1, and force the row to `running` the way a
# process killed between opening the job and writing its steps would leave it.
db.execute("UPDATE tasks SET status = 'running' WHERE job_id = ?", (job,))
row = db.query("SELECT status FROM tasks WHERE job_id = ?", (job,))[0]
steps = tasks.step_statuses(job)
print(f"seeded job={job} status={row['status']} steps={steps}")
if row["status"] != "running":
    raise SystemExit("seed failed: job is not running")
if steps != ["succeeded", "pending"]:
    raise SystemExit(f"seed failed: unexpected steps {steps}")
Path(home / "seeded_job_id").write_text(job)
PY
SEED_RC=$?
cat "$OUT.seed" | tee -a "$OUT"
[ "$SEED_RC" -eq 0 ] || fail "seeding failed (exit $SEED_RC)"
JOB=$(cat "$PROFILE/seeded_job_id")
say "seeded job: $JOB"

# --- 2. Start the packaged app and let startup reconcile --------------------
say "launching $BIN on :$PORT"
JARVIS_HOME="$PROFILE" JARVIS_BACKEND_PORT="$PORT" \
    "$BIN" >"$PROJECT_DIR/build/artifacts/g06/app_stdout.log" \
          2>"$PROJECT_DIR/build/artifacts/g06/app_stderr.log" &
APP_PID=$!
cleanup() {
    kill "$APP_PID" 2>/dev/null
    for _ in 1 2 3 4 5; do kill -0 "$APP_PID" 2>/dev/null || break; sleep 1; done
    kill -9 "$APP_PID" 2>/dev/null
}
trap cleanup EXIT

DEADLINE=$(( $(date +%s) + 90 ))
BODY=""
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
    kill -0 "$APP_PID" 2>/dev/null || { tail -30 "$PROJECT_DIR/build/artifacts/g06/app_stderr.log" | tee -a "$OUT"; fail "app exited"; }
    BODY=$(curl -sS --max-time 3 "http://127.0.0.1:$PORT/health/identity" 2>/dev/null)
    [ -n "$BODY" ] && break
    sleep 1
done
[ -n "$BODY" ] || fail "no answer on :$PORT within 90s"
say "backend: up"

# --- 3. Ask what the job reports now ---------------------------------------
TOKEN=$(cat "$PROFILE/api_token")
curl -sS --max-time 8 -H "Authorization: Bearer $TOKEN" \
    "http://127.0.0.1:$PORT/tasks/$JOB" -o "$PROJECT_DIR/build/artifacts/g06/job.json" \
    || fail "could not read the job"

"$PROJECT_DIR/.venv/bin/python" - "$PROJECT_DIR/build/artifacts/g06/job.json" >"$OUT.assert" 2>&1 <<'PY'
import json, sys
path = sys.argv[1]
raw = open(path).read()
if not raw.strip():
    print("FAIL: empty response"); raise SystemExit(1)
job = json.loads(raw)
status = job.get("status")
steps = [s.get("status") for s in job.get("steps", [])]
print(f"reported status={status} steps={steps}")
problems = []
if status == "running":
    problems.append("still reports `running` after a restart -- the stale row was not repaired")
if status != "incomplete":
    problems.append(f"expected `incomplete` (a step the plan never reached), got {status!r}")
if len(steps) != 2:
    problems.append(f"expected 2 steps, got {len(steps)}")
if problems:
    for p in problems: print("  FAIL:", p)
    raise SystemExit(1)
print("  PASS: the crash-left job was reconciled to `incomplete` at startup")
PY
ASSERT_RC=$?
cat "$OUT.assert" | tee -a "$OUT"
[ "$ASSERT_RC" -eq 0 ] || fail "restart reconciliation did not happen (exit $ASSERT_RC)"

say "PASS: G06 restart recovery exercised end to end on the packaged app"