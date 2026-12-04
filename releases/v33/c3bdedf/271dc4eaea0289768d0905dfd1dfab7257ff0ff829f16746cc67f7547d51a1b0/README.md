# Vantage 0.2.0 — source c3bdedf

- Source revision: `c3bdedf` (working tree clean at build)
- Artifact: `dist/Vantage-0.2.0.dmg`
- SHA-256: `271dc4eaea0289768d0905dfd1dfab7257ff0ff829f16746cc67f7547d51a1b0`
- Size: 115067275 bytes
- Built: 2026-12-04

Current pointer for source `c3bdedf` (the only digest directory for it).

Verified: DMG mounts, its `Vantage.app` is stamped `revision=c3bdedf`
`working_tree=clean`; `scripts/verify_packaged_app.sh` launched the bundle and
the backend answered `0.2.0@c3bdedf` with `code.stale=false` and the dashboard
at HTTP 200. Ad-hoc signed, not notarized (Gatekeeper rejects a downloaded
copy — owner credential, not a code fix).

This candidate supersedes `ba1ea72` and includes the corrected diff-apply write
guard and collection matcher (`docs/ACP_REPORT.md` §"The S1 fix was incomplete").
