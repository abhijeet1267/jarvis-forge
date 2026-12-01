#!/usr/bin/env bash
# Run a one-off Python diagnostic against DISPOSABLE Vantage state.
#
#   scripts/isolated_python.sh -c 'from jarvis.core.orchestrator import JarvisCore; ...'
#   scripts/isolated_python.sh path/to/script.py
#
# Why this exists: a diagnostic that builds JarvisCore() without setting
# JARVIS_HOME opens the operator's real profile. That happened once and wrote 500
# synthetic rows into a live audit chain. This launcher makes the isolated form
# the easy form, so the convenient path and the safe path are the same path.
#
# The temporary home is removed on exit unless JARVIS_KEEP_TEST_HOME=1 is set.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-$REPO_ROOT/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3)"
fi

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <script.py> [args...]   |   $0 -c '<code>'" >&2
  exit 2
fi

HOME_DIR="$(mktemp -d "${TMPDIR:-/tmp}/vantage-diag-XXXXXX")"
cleanup() {
  if [ "${JARVIS_KEEP_TEST_HOME:-0}" = "1" ]; then
    echo "kept isolated home: $HOME_DIR" >&2
  else
    rm -rf "$HOME_DIR"
  fi
}
trap cleanup EXIT

# Both are required: JARVIS_HOME is where state goes, JARVIS_TEST_CONTROL makes
# jarvis.db.isolation refuse the real profile if anything redirects around it.
export JARVIS_HOME="$HOME_DIR"
export JARVIS_TEST_CONTROL="diagnostic"
export JARVIS_LOG_LEVEL="${JARVIS_LOG_LEVEL:-WARNING}"

echo "isolated home: $HOME_DIR" >&2
# Deliberately not `exec`: exec would replace this shell, so the EXIT trap would
# never run and the temporary home would be left on disk after every diagnostic.
# Run as a child and let the trap clean up.
"$PY" "$@"
status=$?
exit "$status"