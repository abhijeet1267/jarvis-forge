#!/usr/bin/env bash
# Idempotency-key check: executes the key-lifecycle rules and drives the REAL
# ConversationService + APIClient against a local stub backend that records
# every `Idempotency-Key` it receives. Proves the header is on the wire for
# /command, reused on retry, fresh for a new send, and absent on other routes.
#
# XCTest cannot run in this environment (Command Line Tools only), so this is
# the execute-and-assert path the other IntegrationHarness scripts use.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$(cd "$DIR/.." && pwd)"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
cp "$DIR/idempotency_key_stub_backend.py" "$OUT/server.py"
sed -i.bak "s#^BASE = \"/tmp/idem_harness\"#BASE = \"$OUT\"#" "$OUT/server.py"
cp "$DIR/idempotency_key_check.swift" "$OUT/main.swift"
sed -i.bak "s#^let BASE = \"/tmp/idem_harness\"#let BASE = \"$OUT\"#" "$OUT/main.swift"
PY="${PYTHON:-python3}"
"$PY" "$OUT/server.py" > "$OUT/server.log" 2>&1 &
SRV=$!
# Compile the whole of Sources/ (the @main entry point excluded, since the
# driver supplies its own top-level code) so a new file cannot make this
# harness silently stop compiling.
SOURCES=$(find "$APP/Sources" -name '*.swift' ! -name 'VantageApp.swift' | sort)
# shellcheck disable=SC2086
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/swiftc_dependencies.sh"
swiftc -O -o "$OUT/harness" $SOURCES "$OUT/main.swift" $SWIFTC_DEPENDENCY_FLAGS
( "$OUT/harness" > "$OUT/result.log" 2>&1 ) &
H=$!
ok=1
for _ in $(seq 1 120); do kill -0 "$H" 2>/dev/null || break; sleep 0.5; done
if kill -0 "$H" 2>/dev/null; then ok=0; kill -9 "$H" 2>/dev/null || true; fi
kill "$SRV" 2>/dev/null || true
echo "=== idempotency-key check ==="
cat "$OUT/result.log" 2>/dev/null || true
passed=0
[ "$ok" = "1" ] && grep -q "all idempotency-key checks passed" "$OUT/result.log" 2>/dev/null && passed=1
[ "$passed" = "1" ] && exit 0 || exit 1
