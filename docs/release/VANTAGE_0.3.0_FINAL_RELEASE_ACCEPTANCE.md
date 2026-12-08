# VANTAGE 0.3.0 — FINAL RELEASE ACCEPTANCE REPORT

**Date**: 2026-12-08
**Repository**: `/Users/abhijeetmiskin/AppData/Vantage`
**Branch**: `main` (`origin/main`: `https://github.com/abhijeet1267/jarvis-forge.git`, not pushed)

---

## 1. Verdict

**VERIFIED LOCAL RELEASE CANDIDATE** (Apple `CFBundleVersion` compliance resolved, dual provenance sealed, `272 passed, 5 skipped, 0 failed`).

**NOT YET PRODUCTION DISTRIBUTION READY**: External distribution remains gated on owner-run unsandboxed `hdiutil` DMG rebuild/mount for `99019c5`, Apple Developer ID signing, Apple notarization/stapling, `/Applications/Vantage.app` owner acceptance, and full `macos-latest` GitHub Actions CI run.

---

## 2. Frozen Source & Apple-Compliant Bundle Metadata

- **Frozen Code SHA**: `99019c5a6c28c0c81dbbfee4c96264f23c15de3e` (`99019c5`, `working_tree=clean`)
  - Supersedes prior `2233ef0` candidate specifically to remediate non-compliant `CFBundleVersion = 2233ef0` (Git SHA) and add sealed `BUILD_PROVENANCE.json` to `scripts/build_native_bundle.py`.
- **User-Visible Version (`CFBundleShortVersionString`)**: `0.3.0`
- **Apple-Compliant Numeric Build (`CFBundleVersion`)**: **`3`**
  - Monotonic history verified: `0.2.0` root bundle (`1`) → `0.2.0` `dist/Vantage.app` (`2`) → `0.3.0` (`3`, matching `RELEASE_MANIFEST.json["build"]`).
  - Enforced by `^\d+(?:\.\d+){0,2}$` validator in both `scripts/build_native_bundle.py` and `build_app.py`, pinned across 12 invalid-format + 4 valid-format regression cases in `tests/test_audit_regressions.py`.
- **Bundle Identifiers & Deployment Targets**:
  - Native SwiftUI bundle (`macos/Vantage/Vantage.app`): `com.jarvisforge.vantage`, `LSMinimumSystemVersion = 13.0`, `Mach-O 64-bit executable arm64`.
  - Source plist template (`macos/Vantage/Resources/Info.plist`): updated to `0.3.0` / `3`.
  - Python/launcher bundle spec (`build_app.py`): `com.jarvisforge.app`, `0.3.0` / `3`, `LSMinimumSystemVersion = 11.0` (legacy `dist/Vantage.app` on disk remains untouched at `0.2.0` / build `2`; sandbox blocks `iconutil` rebuild).

---

## 3. Bundle Paths, Binary Hash & DMG Status

- **Verified Native Candidate Bundle**: `macos/Vantage/Vantage.app`
  - Executable: `macos/Vantage/Vantage.app/Contents/MacOS/Vantage`
  - Executable SHA-256: `350c3e16c6e6c1d84a4f3212bc3f7fd2729097aad6ca465341fdf706ca5c701c`
  - Prior `2233ef0` bundle backed up safely to `/tmp/vantage-0.3.0-prev-2233ef0-backup`.
- **Packaged Backend Standalone Boot Verification** (executed from `/tmp` with `PYTHONDONTWRITEBYTECODE=1` and zero repo on `PYTHONPATH`):
  - Output: `BOOT_OK 0.3.0 99019c5 tools=229 agents=17`
  - Post-boot `codesign --verify --deep --strict macos/Vantage/Vantage.app`: **`OK`** (no `.pyc` seal breakage).
- **DMG Status (`OWNER ACTION REQUIRED`)**:
  - Existing `dist/Vantage-0.3.0.dmg` (`133,584,463` B, SHA-256 `8687010bb904327009a33c487de5db1ed8d6ceb5cf135bc5588c0a5c4118a30e`, `hdiutil verify: VALID`) was built from `2233ef0` and is preserved untouched.
  - Because `hdiutil create` and `hdiutil attach` fail inside the macOS sandbox (`Device not configured`), packaging the new `99019c5` (`CFBundleVersion = 3`) DMG into a fresh candidate filename (`dist/Vantage-0.3.0-build3-99019c5.dmg`) and mounting it read-only to verify binary parity is marked **OWNER ACTION REQUIRED** (exact commands in §8).

---

## 4. Dual Provenance Verification (`macos/Vantage/Vantage.app`)

Both `BUILD_PROVENANCE.txt` and `BUILD_PROVENANCE.json` are sealed inside `macos/Vantage/Vantage.app/Contents/Resources/` and agree on every field:
- `version`: `0.3.0`
- `build`: `3`
- `revision`: `99019c5`
- `git_commit`: `99019c5a6c28c0c81dbbfee4c96264f23c15de3e`
- `working_tree`: `clean`
- `bundle_id`: `com.jarvisforge.vantage`
- `build_timestamp_utc`: `2026-12-08T05:47:17Z`
- `uv_lock_sha256` / `lockfile_sha256`: `4804727bb4428d6b1baa8fa6665f112cf27ab9b3c95cc7b82cc36ea4ba0a1a69`
- `signing_identity`: `ad-hoc`, `release_channel`: `local-rc`

---

## 5. Manifest & Test Results

- **Frozen Manifest (`build/artifacts/release-candidate/RELEASE_MANIFEST.json`)**: Updated to `source_revision: "99019c5"`, `app_version: "0.3.0"`, `working_tree_at_build: "clean"`; `artifact` left empty until the owner runs `hdiutil` for `99019c5` (never falsely attributing the `2233ef0` DMG to `99019c5`).
- **Full 16-Suite Regression Set** (`tests/test_audit_regressions.py`, `tests/test_phase95_release_integrity.py`, `tests/test_release_manifest_contract.py`, `tests/test_package_integrity.py`, `tests/test_phase96_release_preparation.py`, `tests/test_phase91_voice_agent_integration.py`, `tests/test_security.py`, `tests/test_mission_runner.py`, `tests/test_mission_approval_refusals.py`, `tests/test_mission_midrun_cancel.py`, `tests/test_mission_outcome_consistency.py`, `tests/test_approval_settles_mission.py`, `tests/test_phone_cannot_drive_a_mission.py`, `tests/test_permission_leases.py`, `tests/test_m1_local_intelligence_engine.py`, `tests/test_m3_grounded_workflows.py`):
  - Exit code: `0`
  - Result: **`272 passed, 5 skipped, 0 failed` (`6.72s`)**
- **`scripts/build_native_bundle.py --check`** (at `99019c5`): Exit code `0` — **`OK — matches the checkout at 99019c5 (version 0.3.0)`**.

---

## 6. Code Signing & Notarization State

- **Current Signing State**: Ad-hoc local testing signature (`codesign --verify --deep --strict`: **`OK`**, `Signature=adhoc`, `TeamIdentifier=not set`).
- **Developer ID Distribution Signing**: **OWNER ACTION REQUIRED** (no Developer ID certificate accessed or invented).
- **Apple Notarization & Stapling**: **OWNER ACTION REQUIRED** (`notarytool` present at `/Library/Developer/CommandLineTools/usr/bin/notarytool`; not submitted).

---

## 7. Historical Artifact Preservation

All prior release artifacts remain byte-for-byte untouched:
- `dist/Vantage-0.2.0.dmg`: `125,227,740` B, SHA-256 `2d4f61a6fd613d2a05cfd7e119c73bacd75ae3a10abb597959172fa5fe0dc35f`
- `dist/Vantage-0.2.0-f9d7564.dmg`: `125,925,557` B, SHA-256 `528e405c54e768529dd37b8d637ffa5eb83f13ccc55ef74f1613d4c77d9332ef`
- `dist/Vantage-0.3.0.dmg` (prior `2233ef0` candidate): `133,584,463` B, SHA-256 `8687010bb904327009a33c487de5db1ed8d6ceb5cf135bc5588c0a5c4118a30e`
- `/Applications/Vantage.app`, `ios/`, and all 5 pre-existing untracked files remain untouched; nothing pushed to GitHub.

---

## 8. Remaining Owner Actions (macOS Terminal Outside Sandbox)

### 1. Package, Mount & Independently Verify the `99019c5` (`CFBundleVersion = 3`) DMG
```bash
cd /Users/abhijeetmiskin/AppData/Vantage
STAGE=$(mktemp -d) && cp -R macos/Vantage/Vantage.app "$STAGE/Vantage.app" && ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Vantage 0.3.0" -srcfolder "$STAGE" -ov -format UDZO dist/Vantage-0.3.0-build3-99019c5.dmg && rm -rf "$STAGE"
hdiutil verify dist/Vantage-0.3.0-build3-99019c5.dmg
hdiutil attach -readonly -nobrowse -mountpoint /tmp/vantage-0.3.0-mnt dist/Vantage-0.3.0-build3-99019c5.dmg
/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" -c "Print :CFBundleVersion" -c "Print :CFBundleIdentifier" /tmp/vantage-0.3.0-mnt/Vantage.app/Contents/Info.plist
cat /tmp/vantage-0.3.0-mnt/Vantage.app/Contents/Resources/BUILD_PROVENANCE.txt
cat /tmp/vantage-0.3.0-mnt/Vantage.app/Contents/Resources/BUILD_PROVENANCE.json
shasum -a 256 /tmp/vantage-0.3.0-mnt/Vantage.app/Contents/MacOS/Vantage macos/Vantage/Vantage.app/Contents/MacOS/Vantage
hdiutil detach /tmp/vantage-0.3.0-mnt
scripts/write_release_manifest.sh --app macos/Vantage/Vantage.app --dmg dist/Vantage-0.3.0-build3-99019c5.dmg
```
Once verified, optionally promote `dist/Vantage-0.3.0-build3-99019c5.dmg` to `dist/Vantage-0.3.0.dmg` (after backing up the `2233ef0` DMG) and re-run `scripts/write_release_manifest.sh`.

### 2. Trigger Full CI, Developer ID Signing, Notarization & `/Applications` Install
- Push `main` (`git push origin main`) to run `.github/workflows/ci.yml` (`macos` `swift test`, Python 3.11/3.12 live-socket tests, Android Gradle unit tests).
- Sign with Apple Developer ID (`--options runtime --timestamp`), submit via `xcrun notarytool submit --wait`, staple with `xcrun stapler staple`, and verify with `spctl -a -t open`.
- Install to `/Applications/Vantage.app` with backup rollback when ready.
