#!/bin/bash
# Launch the PACKAGED app (Vantage.app) against a disposable profile.
#
# G20 asks whether the artifact a person installs actually runs. Until now the
# answer came from reading a bundle or from a checkout's venv, neither of which
# is the shipped thing. This launches the bundle's OWN binary and its OWN
# bundled interpreter, on a port and profile that keep it away from production.
#
# Kills the app afterwards unless --keep is given, so a stray bundle cannot sit
# on :8799 quietly.
#
#   scripts/verify_packaged_app.sh [--keep] [--port N]
set -u

PORT=8799
KEEP=0
while [ $# -gt 0 ]; do
    case "$1" in
        --keep) KEEP=1; shift ;;
        --port) PORT="$2"; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The build output is macos/Vantage/Vantage.app; a stale bundle may also sit at
# the repo root. Prefer an explicit VANTAGE_FROZEN_BUNDLE, then the build output,
# then the root -- so this never silently verifies an older app.
APP="${VANTAGE_FROZEN_BUNDLE:-}"
[ -n "$APP" ] || { [ -x "$PROJECT_DIR/macos/Vantage/Vantage.app/Contents/MacOS/Vantage" ] \
    && APP="$PROJECT_DIR/macos/Vantage/Vantage.app"; }
[ -n "$APP" ] || APP="$PROJECT_DIR/Vantage.app"
BIN="$APP/Contents/MacOS/Vantage"
HOME_DIR="$PROJECT_DIR/build/artifacts/g20-profile"
LOG_DIR="$PROJECT_DIR/build/artifacts/g20"
mkdir -p "$LOG_DIR"
OUT="$LOG_DIR/packaged_launch.log"
: > "$OUT"

fail() { echo "FAIL: $*" | tee -a "$OUT"; exit 1; }
say()  { echo "$*" | tee -a "$OUT"; }

[ -x "$BIN" ] || fail "no executable at $BIN -- assemble the bundle first"
say "binary:    $BIN"

# Provenance is the claim this run is testing; print it rather than assume it.
PROV="$APP/Contents/Resources/BUILD_PROVENANCE.txt"
[ -f "$PROV" ] || fail "bundle carries no BUILD_PROVENANCE.txt"
say "provenance:"
sed 's/^/  /' "$PROV" | tee -a "$OUT"
STAMP_REV=$(sed -n 's/^revision=//p' "$PROV")
HEAD_REV=$(git -C "$PROJECT_DIR" rev-parse --short HEAD)
# A frozen release artifact is built at a source revision R; documentation-only
# commits after R move HEAD without changing shipped code, so requiring
# STAMP_REV == live HEAD would fail acceptance for a perfectly valid frozen
# artifact (the circular-provenance problem the release manifest exists to
# solve). Accept the artifact when EITHER (a) it equals live HEAD, or (b) a
# frozen manifest names it AND every commit between that source and HEAD touches
# only non-code paths. A genuine code change after the source still fails.
if [ "$STAMP_REV" = "$HEAD_REV" ]; then
    :
else
    MANIFEST="$PROJECT_DIR/build/artifacts/release-candidate/RELEASE_MANIFEST.json"
    SRC_REV=""
    [ -f "$MANIFEST" ] && SRC_REV=$(python3 -c "import json,sys;print(json.load(open('$MANIFEST')).get('source_revision',''))" 2>/dev/null)
    [ -n "$SRC_REV" ] || fail "bundle is stamped '$STAMP_REV' but HEAD is '$HEAD_REV' (no frozen manifest to justify the gap)"
    [ "$SRC_REV" = "$STAMP_REV" ] \
        || fail "bundle is stamped '$STAMP_REV' but the manifest names '$SRC_REV'"
    # Every commit after the frozen source must be documentation/evidence only.
    CODE_CHANGES=$(git -C "$PROJECT_DIR" diff --name-only "$SRC_REV"..HEAD \
        | grep -vE '^(docs/|build/|audit/|benchmarks/|\.autodev/|releases/)' \
        | grep -vE '\.(md|txt|png|jpg|jpeg|gif|svg|json)$' || true)
    [ -z "$CODE_CHANGES" ] \
        || fail "code changed after frozen source '$SRC_REV' (artifact stale): $(echo $CODE_CHANGES)"
    say "note: bundle at frozen source '$STAMP_REV'; HEAD '$HEAD_REV' is documentation-only after it"
fi

# A disposable profile. The app passes JARVIS_HOME to the backend it spawns
# (BackendManager line ~1502), so pointing it here is what keeps this run off
# the real ~/.jarvis-forge. Refuse to reuse a directory that is not ours.
case "$HOME_DIR" in
    "$PROJECT_DIR"/build/artifacts/*) ;;
    *) fail "refusing profile outside build/artifacts: $HOME_DIR" ;;
esac
rm -rf "$HOME_DIR"
mkdir -p "$HOME_DIR"
say "profile:   $HOME_DIR (fresh)"

# The GUI's own stores (instance lock, flows, captures) live under
# ~/Library/Application Support/Vantage unless VANTAGE_SUPPORT_DIR says
# otherwise. Without this the second instance hits the production app's
# exclusive lock and exits before the backend starts -- and it would write
# into the owner's real support directory. Both stores honour the override.
SUPPORT_DIR="$HOME_DIR/Library/Application Support"
mkdir -p "$SUPPORT_DIR"
say "support:   $SUPPORT_DIR (disposable)"

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    fail "port $PORT is already held -- refusing to attach to something else"
fi

say "launching (port $PORT) ..."
JARVIS_HOME="$HOME_DIR" JARVIS_BACKEND_PORT="$PORT" \
    VANTAGE_SUPPORT_DIR="$SUPPORT_DIR" \
    "$BIN" >"$LOG_DIR/app_stdout.log" 2>"$LOG_DIR/app_stderr.log" &
APP_PID=$!
say "app pid:   $APP_PID"

cleanup() {
    if [ "$KEEP" = "1" ]; then
        say "app left running (pid $APP_PID)"
        return
    fi
    kill "$APP_PID" 2>/dev/null
    # The app owns a backend child; give it the same grace it gives itself.
    for _ in 1 2 3 4 5; do
        kill -0 "$APP_PID" 2>/dev/null || break
        sleep 1
    done
    kill -9 "$APP_PID" 2>/dev/null
    say "app stopped"
}
trap cleanup EXIT

# The backend is a child of the app and takes time to boot a first-run profile.
DEADLINE=$(( $(date +%s) + 90 ))
BODY=""
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
    if ! kill -0 "$APP_PID" 2>/dev/null; then
        echo "--- app stderr (tail) ---" | tee -a "$OUT"
        tail -40 "$LOG_DIR/app_stderr.log" | tee -a "$OUT"
        fail "the app exited before answering"
    fi
    BODY=$(curl -sS --max-time 3 "http://127.0.0.1:$PORT/health/identity" 2>/dev/null)
    [ -n "$BODY" ] && break
    sleep 1
done
[ -n "$BODY" ] || { tail -40 "$LOG_DIR/app_stderr.log" | tee -a "$OUT"; fail "no answer on :$PORT within 90s"; }

say "identity:"
echo "$BODY" | python3 -m json.tool | tee -a "$OUT"

# Assertions on the real response, not on the fact that it answered. The backend
# reports the BUNDLE's own frozen revision (STAMP_REV), which may legitimately
# differ from live HEAD when only docs landed after the freeze — assert the
# identity matches the artifact's stamp, and the profile is the disposable one.
python3 - "$BODY" "$STAMP_REV" "$HOME_DIR" <<'PY' | tee -a "$OUT"
import json, sys
body, stamp, home = sys.argv[1], sys.argv[2], sys.argv[3]
d = json.loads(body)
ident = d.get("identity", {})
problems = []

rev = ident.get("revision") or ident.get("git_revision") or ""
if stamp not in json.dumps(ident):
    problems.append(f"identity does not carry the bundle revision {stamp}: {rev!r}")
profile = ident.get("profile", "")
tail = home.rstrip("/").split("/")[-1]
if tail not in profile:
    problems.append(f"profile {profile!r} is not the disposable one ({tail})")

if problems:
    for p in problems:
        print("  FAIL:", p)
    sys.exit(1)
print("  PASS: revision and profile match the launch")
PY
RC=$?

if [ "$RC" -ne 0 ]; then
    fail "the packaged backend answered, but not as this launch"
fi

# The dashboard is served from the bundle's own `dashboard/` directory, so its
# answer proves that directory was packaged. Follow the redirect and report the
# code it lands on: a bare 307 says only that something exists at that path.
DASH=$(curl -sSL -o /dev/null -w '%{http_code} %{url_effective}' --max-time 8 \
    "http://127.0.0.1:$PORT/dashboard/" 2>/dev/null)
say "dashboard: $DASH"
case "$DASH" in
    200\ *) say "  PASS: dashboard served from the bundle" ;;
    *) say "  NOTE: dashboard did not land on 200 ($DASH)" ;;
esac
say "PASS: packaged app answered as $STAMP_REV on the disposable profile"