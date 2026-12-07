#!/bin/bash
# Write the frozen release manifest that tests/test_release_manifest_contract.py
# reads. Run this ONCE, after the candidate app and DMG are built from a frozen
# source revision. It records the source revision, the artifact path and its
# full SHA-256, and the package provenance read from inside the bundle.
#
# This breaks the rebuild circularity: BUILD_PROVENANCE.txt embeds the commit,
# so the digest changes with every build; the manifest is the external record
# that names the exact artifact and the exact source, and it is NOT embedded in
# the artifact (so recording it never changes the artifact).
#
# Usage:
#   scripts/write_release_manifest.sh [--app Vantage.app] [--dmg dist/Vantage-0.2.0.dmg]
set -euo pipefail
cd "$(dirname "$0")/.."

# Resolve the bundle through the same contract the tests use, so the manifest
# records the exact artifact the packaged tests verify. VANTAGE_FROZEN_BUNDLE
# wins; otherwise the build output macos/Vantage/Vantage.app, then root.
PYTHON_FOR_RESOLVE="${PYTHON:-.venv/bin/python}"
APP="${VANTAGE_FROZEN_BUNDLE:-}"
if [ -z "$APP" ]; then
    APP="$("$PYTHON_FOR_RESOLVE" -c 'from jarvis.release_bundle import resolve_bundle; import sys; p=resolve_bundle(); print(p if p else "")' 2>/dev/null || true)"
fi
[ -n "$APP" ] || APP="Vantage.app"
DEFAULT_VER="$(cat macos/Vantage/VERSION 2>/dev/null | tr -d '[:space:]' || echo "0.3.0")"
DMG="dist/Vantage-${DEFAULT_VER}.dmg"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --app) APP="$2"; shift 2 ;;
        --dmg) DMG="$2"; shift 2 ;;
        -h|--help) echo "usage: $0 [--app PATH] [--dmg PATH]"; exit 0 ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

[ -d "$APP" ] || { echo "ERROR: no app bundle at $APP" >&2; exit 1; }
[ -f "$DMG" ] || { echo "ERROR: no DMG at $DMG" >&2; exit 1; }

PROV="$APP/Contents/Resources/BUILD_PROVENANCE.txt"
[ -f "$PROV" ] || { echo "ERROR: bundle has no BUILD_PROVENANCE.txt" >&2; exit 1; }
REVISION=$(sed -n 's/^revision=//p' "$PROV" | head -1)
TREE=$(sed -n 's/^working_tree=//p' "$PROV" | head -1)
VERSION=$(sed -n 's/^version=//p' "$PROV" | head -1)

# The manifest must name a real commit, and it must equal the bundle's stamp.
git rev-parse --verify "${REVISION}^{commit}" >/dev/null 2>&1 \
    || { echo "ERROR: bundle revision $REVISION is not a commit in this repo" >&2; exit 1; }

DMG_SHA=$(shasum -a 256 "$DMG" | awk '{print $1}')
DMG_BYTES=$(stat -f%z "$DMG" 2>/dev/null || stat -c%s "$DMG")

OUT="build/artifacts/release-candidate/RELEASE_MANIFEST.json"
mkdir -p "$(dirname "$OUT")"

# Use this checkout's interpreter, not a hardcoded absolute path: the repo was
# consolidated into AppData/Vantage (2026-12), and the old hardcoded
# /AppData/v27-product/.venv no longer exists, so the script failed before it
# could write anything.
PYTHON="${PYTHON:-.venv/bin/python}"
[ -x "$PYTHON" ] || { echo "ERROR: no interpreter at $PYTHON (set PYTHON=...)" >&2; exit 1; }

# Python builds the JSON so escaping is correct and the file is stable/readable.
"$PYTHON" - "$REVISION" "$TREE" "$VERSION" "$DMG" "$DMG_SHA" "$DMG_BYTES" "$OUT" <<'PY'
import json, sys, datetime, subprocess
rev, tree, version, dmg, sha, size, out = sys.argv[1:8]
head = subprocess.run(["git","rev-parse","--short","HEAD"],capture_output=True,text=True).stdout.strip()
manifest = {
    "schema": "vantage-release-manifest/1",
    "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "source_revision": rev,
    "working_tree_at_build": tree,
    "app_version": version,
    "head_at_manifest_write": head,
    "artifact": {
        "path": dmg,
        "sha256": sha,
        "bytes": int(size),
        "format": "dmg",
    },
}
with open(out, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
print(f"wrote {out}")
print(f"  source_revision={rev}  head_now={head}  working_tree={tree}")
print(f"  {dmg}  sha256={sha}")
PY

echo "==> Verifying the manifest against its contract"
"$PYTHON" -m pytest \
    tests/test_release_manifest_contract.py tests/test_package_integrity.py \
    -q -p no:cacheprovider