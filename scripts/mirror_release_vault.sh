#!/usr/bin/env bash
# Mirror the in-repo release vault to a durable location outside any checkout.
#
# The in-repo vault (releases/v33/<source>/<digest>/) keeps the record files in
# git but not the DMG binaries. Repository consolidation has destroyed historical
# DMGs before. This copies every AVAILABLE binary + its record files to a
# digest-addressed mirror, verifies each copy against its recorded digest, and
# refuses to overwrite a different artifact under an existing digest.
#
# Default mirror: ${VANTAGE_RELEASE_MIRROR:-$HOME/AppData/Vantage-releases}
# The mirror lives outside the checkout, so `git clean`, a worktree removal, or
# a re-clone cannot remove it. It is idempotent: re-running copies only what is
# missing or changed, and never rewrites a verified artifact.
set -euo pipefail
cd "$(dirname "$0")/.."

MIRROR="${VANTAGE_RELEASE_MIRROR:-$HOME/AppData/Vantage-releases}"
SRC="releases"

[ -d "$SRC" ] || { echo "no releases/ dir; nothing to mirror"; exit 0; }
mkdir -p "$MIRROR"

copied=0; skipped=0; failed=0
# Find every digest directory (records live there; a DMG may or may not).
while IFS= read -r digest_dir; do
    src_name=$(basename "$digest_dir")
    src_rev=$(basename "$(dirname "$digest_dir")")
    dest="$MIRROR/v33/$src_rev/$src_name"
    mkdir -p "$dest"

    # Record files always mirror (cheap, survive even if the DMG is gone).
    for f in README.md SHA256 RELEASE_MANIFEST.json MAC_PROVENANCE.txt; do
        [ -f "$digest_dir/$f" ] && cp -f "$digest_dir/$f" "$dest/$f"
    done

    dmg="$digest_dir/Vantage-0.2.0.dmg"
    [ -f "$dmg" ] || continue   # record-only candidate: nothing to copy

    # Verify the SOURCE against its digest before trusting it.
    actual=$(shasum -a 256 "$dmg" | awk '{print $1}')
    if [ "$actual" != "$src_name" ]; then
        echo "FAIL: $dmg hashes $actual, not its digest $src_name" >&2
        failed=$((failed+1)); continue
    fi

    if [ -f "$dest/Vantage-0.2.0.dmg" ]; then
        dest_hash=$(shasum -a 256 "$dest/Vantage-0.2.0.dmg" | awk '{print $1}')
        if [ "$dest_hash" = "$src_name" ]; then
            skipped=$((skipped+1)); continue   # already a verified copy
        fi
        echo "FAIL: mirror already holds a DIFFERENT artifact under $src_name; refusing to overwrite" >&2
        failed=$((failed+1)); continue
    fi

    # temp -> verify -> rename, so an interrupted copy never leaves a partial DMG
    tmp="$dest/.Vantage-0.2.0.dmg.tmp.$$"
    cp "$dmg" "$tmp"
    cp_hash=$(shasum -a 256 "$tmp" | awk '{print $1}')
    if [ "$cp_hash" != "$src_name" ]; then
        echo "FAIL: copy of $dmg hashes $cp_hash, not $src_name" >&2
        rm -f "$tmp"; failed=$((failed+1)); continue
    fi
    mv "$tmp" "$dest/Vantage-0.2.0.dmg"
    copied=$((copied+1))
    echo "mirrored $src_rev/$src_name"
done < <(find "$SRC" -mindepth 3 -maxdepth 3 -type d | sort)

echo "=== mirror: $MIRROR ==="
echo "copied=$copied skipped(verified)=$skipped failed=$failed"
[ "$failed" -eq 0 ] || exit 1
