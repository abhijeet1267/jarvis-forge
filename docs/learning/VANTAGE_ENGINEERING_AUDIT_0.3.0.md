# Vantage 0.3.0 Engineering Audit & Learning Record

**Date**: 2026-12-07
**Branch / Baseline HEAD**: `main` at `56f7020b74ac26656236b5fac7f82c3adfe2c88b`
**Scope**: Full-system architecture, tool/agent inventory, voice/wake-word parity, ActionMesh trust boundaries, security static/route audit, E12 build provenance, and regression verification.

## 1. Machine-Verified System Inventory
- **FastAPI Routes**: **225** total routes (`209` auth-protected, `15` intentionally public read-only UI/static/OAuth-callback/liveness routes, `1` intentionally unauthenticated pairing handshake `POST /devices/pair/request` with HTTP 429 flood cap and audit trail).
- **Registered Tools**: **229** tools (`0` duplicates, `0` missing descriptions, `0` missing schemas, `60` requiring explicit confirmation).
  - Risk tier breakdown: `READ: 106`, `LOW: 65`, `EXTERNAL: 26`, `DESTRUCTIVE: 29`, `PHYSICAL: 3`.
  - Cold `JarvisCore()` initialization (including SQLite migrations + memory store + confirmation provenance): **191.3 ms**.
- **Registered Agents**: **17** (`automation`, `calendar`, `car`, `coding`, `design`, `email`, `home`, `laptop`, `laptop_center`, `memory`, `phone`, `planner`, `research`, `robotics`, `scheduler`, `vision`, `watch`).
- **Static Security Scan**: Zero `shell=True`, zero `eval()`/`exec()`/`pickle.loads()`/unsafe `yaml.load()`, and zero hardcoded API keys in tracked `jarvis/` and `macos/Vantage/Sources/`.

## 2. Confirmed Defects & Verified Fixes
1. **F-01 (P1 — Packaging / E12 Provenance)**: `build_app.py` hardcoded `VERSION = "0.2.0"` and `CFBundleVersion = "2"` and never emitted `BUILD_PROVENANCE` into `Contents/Resources/`. **Fix**: `build_app.py` now reads `macos/Vantage/VERSION` and `RELEASE_MANIFEST.json` build number dynamically and writes both `BUILD_PROVENANCE.txt` and `BUILD_PROVENANCE.json` (version, commit SHA, working tree state, UTC timestamp, `uv.lock` SHA-256, bundle ID) before `codesign`.
2. **F-02 (P1 — Release Manifest)**: `RELEASE_MANIFEST.json` contained `"git_commit": "PLACEHOLDER"` and `scripts/write_release_manifest.sh` defaulted to `dist/Vantage-0.2.0.dmg`. **Fix**: Replaced `PLACEHOLDER` with verified commit SHA and derived default DMG filename from `macos/Vantage/VERSION`.
3. **F-03 (P2 — Wake-Word Parity)**: `WakeWordService.swift` (13 phrases) had `"hi advantage"`/`"hi vantage"` but lacked bare `"jarvis"`; `jarvis/config.py` (12 phrases) had `"jarvis"` but lacked `"hi advantage"`/`"hi vantage"`. **Fix**: Unified both lists to the exact same 14 canonical phrases (longest-first) and pinned parity in `tests/test_audit_regressions.py`.
4. **F-04 (P2 — Headless Voice Test)**: `tests/test_phase91_voice_agent_integration.py::test_audio_unavailable_raises_clear_error` evaluated `voice_session.recorder` before monkeypatching, failing on hosts without `ffmpeg`/`sounddevice`. **Fix**: Inject `_UnavailableRecorder` directly into `voice_session._recorder`.
5. **F-05 (P1 — Security / ActionMesh Phone Surface Isolation)**: `GET /missions/{mission_id}/checkpoint` and `GET /missions/{mission_id}/verify-report` were reachable from the narrow `phone` surface because `PHONE_ALLOWED_PREFIXES` matched `/missions/` and `PHONE_DENIED_MISSION_SUFFIXES` omitted both suffixes. **Fix**: Added `"/checkpoint"` and `"/verify-report"` to `PHONE_DENIED_MISSION_SUFFIXES` in `jarvis/api/app.py`, verified by `tests/test_phone_cannot_drive_a_mission.py`.

## 3. Remaining External / Owner Blockers
- **E12 Installed App & DMG Rebuild**: `dist/Vantage-0.2.0.dmg` and `dist/Vantage.app` (`0.2.0`) predate `0.3.0`; `macos/Vantage/Vantage.app` is stamped `0.2.0` (`04628cc`). Rebuilding `Vantage-0.3.0.dmg` and installing to `/Applications/Vantage.app` requires owner approval (explicitly outside sandbox guardrails).
- **Apple Developer ID Signing & Notarization**: Current bundles are ad-hoc signed (`TeamIdentifier=not set`, `notarization_status: local_only_testing`). Public distribution requires an Apple Developer ID certificate and `notarytool` credentials.
- **Full `XCTest` / Socket-Binding Integration Tests**: Local host has CommandLineTools only (no `Xcode.app` for `swift test`), and sandboxed shell blocks `socket.bind(127.0.0.1:0)` for live-server fixtures (`test_companion_gateway.py`, `test_device_delivery_lifecycle.py`, `test_flagship_showcase.py`). Full `swift test` and live-socket tests run in GitHub Actions `.github/workflows/ci.yml` on `macos-latest`.
