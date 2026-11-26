#!/bin/bash
# Flags that let a raw `swiftc` compile a tree which imports a SwiftPM package.
#
# The harness scripts compile `Sources/` directly with `swiftc` instead of going
# through SwiftPM, because they need to replace `VantageApp.swift` with their own
# entry point. That worked while the app had no package dependencies. Adding
# apple/swift-markdown made every one of them fail with:
#
#     error: no such module 'Markdown'
#
# The modules are already built on disk by `swift build`, so the fix is to point
# `swiftc` at them rather than to re-resolve or re-download anything. Sourcing
# this file sets SWIFTC_DEPENDENCY_FLAGS; append it to any swiftc invocation.
#
# Usage:
#   source "$(dirname "$0")/swiftc_dependencies.sh"
#   swiftc -O -o out $SOURCES $SWIFTC_DEPENDENCY_FLAGS
#
# If the build directory is missing — a clean checkout, or someone ran the
# harness before `swift build` — the flags are empty and swiftc reports the
# original "no such module" error against the real cause. That is better than
# hiding it behind a friendly message that guesses.

_VANTAGE_PKG="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_VANTAGE_BUILD="$("swift" build --package-path "$_VANTAGE_PKG" --show-bin-path 2>/dev/null)"

SWIFTC_DEPENDENCY_FLAGS=""
if [ -n "$_VANTAGE_BUILD" ] && [ -d "$_VANTAGE_BUILD" ]; then
    SWIFTC_DEPENDENCY_FLAGS="-I $_VANTAGE_BUILD/Modules -I $_VANTAGE_BUILD"

    # SwiftPM builds dependencies to object files, not .a archives, so they are
    # linked by naming them.
    _VANTAGE_DEPS="Markdown CAtomic cmark_gfm cmark_gfm_extensions"
    for _dep in $_VANTAGE_DEPS; do
        _objdir="$_VANTAGE_BUILD/$_dep.build"
        if [ -d "$_objdir" ]; then
            SWIFTC_DEPENDENCY_FLAGS="$SWIFTC_DEPENDENCY_FLAGS $(find "$_objdir" -name '*.o' | tr '\n' ' ')"
        fi
    done

    # The C modules need their headers on the search path.
    _checkouts="$_VANTAGE_PKG/.build/checkouts"
    for _inc in \
        "$_checkouts/swift-cmark/src/include" \
        "$_checkouts/swift-cmark/extensions/include" \
        "$_checkouts/swift-markdown/Sources/CAtomic/include"
    do
        [ -d "$_inc" ] && SWIFTC_DEPENDENCY_FLAGS="$SWIFTC_DEPENDENCY_FLAGS -I $_inc"
    done
fi

export SWIFTC_DEPENDENCY_FLAGS