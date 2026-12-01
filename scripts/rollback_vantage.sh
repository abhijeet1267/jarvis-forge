#!/bin/bash
# Roll Vantage back to a preserved bundle — safely.
#
# Why this exists: on 2026-11-29 the documented "rollback" was
# `ditto <backup> /Applications/Vantage.app`, run while the app was installed.
# `ditto` copies INTO an existing directory rather than replacing it, so the
# bundle ended up holding files from two revisions. `codesign --verify --strict`
# then reported "a sealed resource is missing or invalid" and the backend would
# not start. Verified outage, not a hypothetical.
#
# Usage:
#   scripts/rollback_vantage.sh <backup-bundle> [--yes]
#
# The target must be a .app that already passes `codesign --verify --strict`.
# Every step verifies before the next one runs, and any failure stops the script
# with the previous state still recoverable.
set -euo pipefail

APP="/Applications/Vantage.app"
BACKUP="${1:-}"
ASSUME_YES="${2:-}"

die() { echo "ERROR: $*" >&2; exit 1; }

[ -n "$BACKUP" ] || die "usage: $0 <backup-bundle> [--yes]"
[ -d "$BACKUP" ] || die "backup not found: $BACKUP"

echo "=== 1. Current application identity ==="
if [ -d "$APP" ]; then
    CUR_STAMP="$(cat "$APP/Contents/Resources/BUILD_PROVENANCE.txt" 2>/dev/null | tr '\n' ' ' || echo '(no stamp)')"
    CUR_SHA="$(shasum -a 256 "$APP/Contents/MacOS/Vantage" 2>/dev/null | awk '{print $1}' || echo '(none)')"
    echo "  installed: $CUR_STAMP"
    echo "  executable: $CUR_SHA"
else
    echo "  (nothing installed at $APP)"
fi

echo "=== 2. Verify the rollback backup before trusting it ==="
codesign --verify --strict "$BACKUP" || die "backup signature is invalid: $BACKUP"
BK_STAMP="$(cat "$BACKUP/Contents/Resources/BUILD_PROVENANCE.txt" 2>/dev/null | tr '\n' ' ' || echo '(no stamp)')"
BK_SHA="$(shasum -a 256 "$BACKUP/Contents/MacOS/Vantage" | awk '{print $1}')"
BK_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$BACKUP/Contents/Info.plist" 2>/dev/null || echo '?')"
echo "  backup:     $BK_STAMP"
echo "  executable: $BK_SHA"
echo "  bundle id:  $BK_ID"
[ "$BK_ID" = "com.jarvisforge.vantage" ] || die "backup is not the Vantage app (id: $BK_ID)"

if [ "$ASSUME_YES" != "--yes" ]; then
    echo
    read -r -p "Roll back to the bundle above? [y/N] " reply
    [ "$reply" = "y" ] || [ "$reply" = "Y" ] || { echo "cancelled"; exit 0; }
fi

echo "=== 3. Gracefully stop the application ==="
osascript -e 'tell application id "com.jarvisforge.vantage" to quit' 2>/dev/null || true
for _ in $(seq 1 20); do
    pgrep -f "/Applications/Vantage.app" >/dev/null 2>&1 || break
    sleep 0.5
done
if pgrep -f "/Applications/Vantage.app" >/dev/null 2>&1; then
    echo "  processes still running; sending TERM to the app's own PIDs"
    pkill -TERM -f "/Applications/Vantage.app" || true
    sleep 2
fi

echo "=== 4. Verify owned services stopped (ports 8765 / 8766) ==="
for port in 8765 8766; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
        OWNER="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN | awk 'NR==2 {print $1" pid "$2}')"
        echo "  port $port still held by: $OWNER"
        case "$OWNER" in
            *Vantage*|*python*) echo "  stopping it"; lsof -tnP -iTCP:"$port" -sTCP:LISTEN | xargs -r kill -TERM ;;
            *) die "port $port is held by an unrelated process; refusing to continue" ;;
        esac
        sleep 2
        lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && \
            die "port $port is still held; refusing to swap bundles under a live backend"
    else
        echo "  port $port free"
    fi
done

echo "=== 5. Move the current bundle aside (never delete it) ==="
if [ -d "$APP" ]; then
    ASIDE="/Applications/Vantage.app.replaced-$(date -u +%Y%m%dT%H%M%SZ)"
    mv "$APP" "$ASIDE"
    echo "  moved to: $ASIDE"
fi

echo "=== 6. Restore into a clean destination ==="
# The bundle must NOT exist here: `ditto` into an existing directory merges.
[ -e "$APP" ] && die "refusing: $APP already exists"
ditto "$BACKUP" "$APP"

echo "=== 7. Verify restored identity and signature ==="
codesign --verify --strict "$APP" || die "restored bundle fails signature verification"
NEW_SHA="$(shasum -a 256 "$APP/Contents/MacOS/Vantage" | awk '{print $1}')"
[ "$NEW_SHA" = "$BK_SHA" ] || die "restored executable differs from the backup"
cat "$APP/Contents/Resources/BUILD_PROVENANCE.txt"
echo "  executable: $NEW_SHA  (matches backup)"

echo "=== 8. Database compatibility ==="
DB="$HOME/.jarvis-forge/jarvis.db"
if [ -f "$DB" ]; then
    echo "  user profile database is NOT touched by this script."
    echo "  The restored app opens whatever schema is on disk; if the newer build"
    echo "  migrated it forward, an older bundle may refuse to open it. That is a"
    echo "  migration limitation, not something this script can undo — restore a"
    echo "  database snapshot deliberately if that happens."
    python3 - "$DB" <<'PY' 2>/dev/null || echo "  (integrity check unavailable)"
import sqlite3, sys
db = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
print("  integrity:", db.execute("pragma integrity_check").fetchone()[0])
for t in ("missions", "messages", "memories"):
    try:
        print(f"  {t}: {db.execute(f'select count(*) from {t}').fetchone()[0]}")
    except Exception:
        pass
PY
fi

echo "=== 9. Relaunch ==="
open -a "$APP"
sleep 12

echo "=== 10. Verify critical functionality ==="
FAIL=0
curl -s -o /dev/null -w "  dashboard: %{http_code}\n" --max-time 6 http://127.0.0.1:8765/dashboard | grep -q "200" || FAIL=1
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 6 http://127.0.0.1:8765/health || echo 000)"
[ "$CODE" = "401" ] || { echo "  health: $CODE (expected 401)"; FAIL=1; }
GCODE="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 6 https://127.0.0.1:8766/health || echo 000)"
[ "$GCODE" = "401" ] || { echo "  gateway: $GCODE (expected 401)"; FAIL=1; }

if [ "$FAIL" = "0" ]; then
    echo "ROLLBACK VERIFIED"
else
    die "rollback completed but health checks failed — investigate before relying on this install"
fi
