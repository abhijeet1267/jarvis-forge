# Campaign 8 — final consolidated report (V33–V38)

Date: 2026-12-02. Continues Campaign 7 from `5bb244d`; completes the concrete
missing implementation it left. Every claim is backed by a committed change or a
measured command.

## 1. State
- **Resumed HEAD:** `5bb244d`.
- **Campaign-8 HEAD:** see `git rev-parse HEAD`; 12 commits `5bb244d..HEAD`.
- **Installed production:** `8e8108a` — untouched. Nothing installed. Nothing pushed.
- **Candidate (current):** `3d89d5f` / dmg
  `5a174f3f17f36736d93ac1c496c5a67b8c55f0edb7bcc17ecc5e6bc9be12ba31` (107M,
  signed, bundle stamped `revision=3d89d5f working_tree=clean`). Verified: the
  DMG's payload contains `credential_store.py` and `data_studio_routes.py`;
  package/manifest/candidate/native-isolation tests 34 passed. Preserved in the
  vault and the durable mirror. The prior `5f63515`/`0099fab9…b842` is preserved
  in both; it was stale by source once campaign-8 changed real product code.

## 2. Actual gaps closed this campaign

### Secure credential architecture (C8-13..17)
`jarvis/security/credential_store.py` — the store that did not exist, which was
the real reason `interop_routes` refused all credentials:
- macOS Keychain via the `security` CLI; no new dependency. The secret never
  enters `jarvis.db`, settings JSON, manifests, logs, or model context.
- `use_credential(connection_id, expected_service, expected_endpoint)` releases
  the secret **only** for the exact service+endpoint the non-secret record names;
  a wrong host or a redirect target raises `ConnectionMismatch` and nothing is sent.
- Revocation/delete idempotent; a separate test keychain prefix keeps tests out
  of production entries; an unavailable keychain reports `CredentialUnavailable`.
- `ServiceClient` gained an optional `connection_id`+`credential_store`; an
  explicit credential still wins; no connection sends no Authorization.
- **Verified**: 8 store tests + 3 binding tests (real Keychain round-trips).
- **Honest limit**: protects a secret at rest and binds its delivery; it cannot
  shield against arbitrary same-user code that holds the keychain item.

### Native Data Studio (C8-18, C8-19)
`DataStudioView.swift` — there was no native view. Import CSV/XLSX (multipart),
typed preview + diagnostics, numeric-column picker, deterministic analyze →
results, via the existing `data_studio_routes.py` (importers/analysis). No new
data code; no imported formula is executed. **Verified L4**: rendered headlessly,
and a real import→analyze round-trip (4 rows in; sales count=4 mean=115.0
min=90 max=150, matching (100+150+90+120)/4).

### Native Owner Acceptance Center (C8-20, C8-21)
`OwnerAcceptanceCenterView.swift` — there was no native view. Fetches
`/acceptance/center` and renders the real per-item status grouped into identity /
native / voice / interoperability / migration. Every status is shown verbatim
(READY / ACTION / BLOCKED / UNKNOWN); an unknown or blocked item is never shown
as success. **Verified**: swift build + headless render showing 6 READY / 1
ACTION / 1 BLOCKED / 1 UNKNOWN with the real candidate digest and on-disk
availability.

### Transport resource bounds (C8-01/02/03)
Measured before: 30 timeouts against a live trickler left 30 abandoned worker
threads (active 2→62); a late worker completed ok=True 0.35 s after the caller
gave up. A process-wide 8-slot cap now bounds outstanding exchanges; beyond it a
call returns a typed **saturated** refusal (UNREACHABLE, provably not sent)
rather than spawning another abandoned worker. Late results are proven discarded
by the join timeout. A new ratchet also covers `opener.open()` sites the old
`urlopen()` grep could not see. **Residual (honest)**: a Python thread cannot be
killed; the cap bounds how many abandoned workers exist, not how long one lives.

### Deterministic test failures (C8-07, C8-08)
The 22 "model" failures were **not** environmental:
- `phase39b` (7): a non-git scratch folder fell through to `create_worktree` and
  failed with WorktreeError — `isolated=''` meant both "not a repo" and "not yet
  tried". An explicit `is_repo` flag now skips worktree creation for a non-repo.
- `phase42` (7): the orchestrator calls the goal interpreter's `complete_json`
  before the conversation call; phase42's stub lacked it, and mission_goals
  didn't catch a provider timeout on that path (would 500). Both fixed.
- `r23` (8): the same third-question path reached the real network in a
  "deterministic" test. The stub now answers the goal-interpreter question as
  "unsupported" without consuming a queued answer.
- All 22 now pass (r23 25, phase42 11, phase39b 16, +local_coder/escalation 51,
  capability registry 49).

### Model structured-output reliability (C8-10/11)
`local_coder._parse_file_blocks` tolerates benign delimiter variants a local
model emits (`--- END FILE ---`) while still refusing structurally broken replies
(missing closer, new opener before close, stray closer, mismatched name); it
applies nothing partially. `_choose_model` prefers a model with recent
structured-output success for coding and records each outcome, instead of ranking
by size/name.

### Durable release retention (C8-32)
`scripts/mirror_release_vault.sh` copies each AVAILABLE binary to a
digest-addressed dir **outside any checkout** (`~/AppData/Vantage-releases`),
verifies every copy, is idempotent, and refuses to overwrite a different artifact
under an existing digest. **Populated**: 3 binaries (5f63515, 10bb8ab, 3907f47),
~333 MB, all digests verified; the location is not a git repo. Guard:
`test_release_mirror_p9` (3 passed).

### One authoritative bundle contract (C8-31)
`jarvis/release_bundle.resolve_bundle` — one order every consumer uses
(`VANTAGE_FROZEN_BUNDLE` → `macos/Vantage/Vantage.app` → root). The package tests,
manifest test, phase89 and `write_release_manifest.sh` resolve through it; a
stale frozen path falls through. Ends the Campaign-7 "copy to satisfy a hardcoded
path" workaround. 16 tests.

### Process isolation (C8-04)
Each isolated test backend now gets its own ephemeral companion-gateway port, so
a leaked gateway on :8766 can no longer block the next test and concurrent test
backends never collide.

### Packaged-DMG acceptance, re-run in isolation (C8-36)
The Campaign-7 reviewer failed on a DMG-mount collision. Re-run here from the
actual `dist/Vantage-0.2.0.dmg` (digest `5a174f3f…ba31`, hash re-checked) under a
private mountpoint, a disposable `JARVIS_HOME`, and port 8799:
- Bundle provenance reads `revision=3d89d5f working_tree=clean`; `codesign
  --verify --deep --strict` rc=0. Payload contains `credential_store.py` and
  `data_studio_routes.py`.
- The bundle's **own** binary and **own** interpreter served
  `/health/identity` → `revision 3d89d5f`, `runtime_mode acceptance`, the
  disposable profile — not the checkout's venv.
- `/dashboard/` → 200 from the bundle's packaged `dashboard/`.
- `/acceptance/center` (real, authenticated): 7 ok / 1 blocked_external
  (ActionMesh not running) / 1 unknown (no frozen manifest inside the app) —
  every status honest, none shown as success.
- `/data-studio/import` → 4 rows; `/data-studio/analyze` → count 4, mean 115.0,
  sum 460, min 90, max 150 — computed by the shipped binary.
- **Teardown verified live for the first time**: after killing the backend pid
  the app's supervisor restarted it (correct); a SIGTERM to the app then exited
  cleanly with **no** backend or companion-gateway children left. Zero tracebacks
  in stderr across the whole run.

## 3. Targets and verification
- Swift app builds with both new views (`swift build` complete).
- Harness renders **15 views** headlessly (14 prior + data-studio + owner-acceptance;
  conversations re-rendered), all non-blank.
- Campaign-touched suites: 146 passed.
- Final comprehensive regression: see §5.

## 4. Remaining BLOCKED_EXTERNAL (honest, and why they are genuinely external)
- **Live authenticated AI Studio / ActionMesh inference**: the software is now
  complete (secure store + bound delivery + connection UI in the views), but the
  owner's scoped credentials for those two services are required to actually
  authenticate. This is no longer an architecture gap.
- **Live microphone / Speech**: owner must grant the macOS permissions.
- **Real production-schema migration**: needs owner authorization for an isolated
  copy; production is never read.
- **Packaged interactive / owner-device acceptance**: needs a seat at the machine.

## 5. Production was NOT modified
`8e8108a` and its data were not touched. No system permission changed. No
external service received project data or secrets.

## 6. Android companion: device acceptance (R7, previously blocked)

The task's recorded blockers were stale. With the on-disk ActionMesh toolchain
(JDK 17, SDK android-34, emulator, eg34 AVD) and no network:
- **Unit tests**: `:app:testDebugUnitTest --offline` → BUILD SUCCESSFUL, **148
  tests / 0 failures** (summed from test-result XML).
- **APK**: `app-debug.apk`, 19,137,126 bytes, sha256 `187250bb…ed2b`.
- **Device runtime**: installed on the headless eg34 emulator; `MainActivity`
  cold-launched in 681 ms; the full Compose UI rendered (Home / Command / Google
  / Approvals / Devices / Settings), Settings reporting the real device id. Zero
  crash-buffer entries.
- **Certificate pinning, both directions, on the device.** The pairing form was
  driven against a live gateway on :8766. A deliberate wrong fingerprint gave
  "Certificate mismatch — … Nothing was stored", with logcat showing
  `PinnedCertificateTrustManager$MismatchException` from a real
  `SSLHandshakeException` — refused at TLS, before any app-layer request. The
  real fingerprint + a real pairing code gave `POST /companion/pairing-redeem →
  200` and authenticated `/health`, `/devices`, `/confirmations` through the
  pinned gateway; the backend registered `phone_74ba9a7f` online.
- **Stable identity**: the id after `pm clear` was the same `phone_74ba9a7f`,
  verifying the fix that used to mint a new id per reinstall.
- **Command round-trip**: on-device Command → `POST /command → 200` (542 ms) with
  the assistant reply rendered in the transcript.

Evidence screenshot: `build/artifacts/campaign8-android/command.png` (discarded
by git, kept on disk). No production backend was contacted, no LAN mode widened,
and the isolated backend/gateway/emulator were all shut down.

## 7. Capability-preset picker: verified (R9.1)

The picker shipped in Campaign 7 but was never accepted — the display locked
before a control could be pressed. A SwiftUI Button cannot be pressed offscreen,
but `DevicePermissionsCard` has no logic beyond three `APIClient` calls, so a new
headless check (`IntegrationHarness/presets_check.swift`, run by
`run_presets_check.sh`, which refuses any port but an explicit non-8765 one)
drives those exact calls against a throwaway real backend. **PASS, exit 0:**
- Registry-derived counts: observer 199/221 restricted, assistant 133, operator
  27, custom 0.
- Escalation order measured on *reachable* capabilities (allowed + behind
  approval), because operator legitimately moves tools from "ask" to "allowed":
  observer 22 < assistant 88 < operator 193 of 221.
- `emergency_stop` is `allowed` under every preset — never restricted.
- A hand-made denial of `write_clipboard` survived custom → observer → operator →
  assistant → operator → observer, still reading `denied_manually` — a preset
  never lifts a person's own denial.
- `applyPreset` reported `granted_anything: false` throughout.

Not done, stated plainly: no pixel-level press of the SwiftUI controls (no GUI
grant); what is verified is the data path and every invariant the controls
present. Recorded in `.autodev/tasks.json` R9.1.

## 8. Pairing copy control: verified, and a real defect fixed (R8.14)

The Copy control existed but had never been pressed. Verifying its wording
surfaced a real defect: the clipboard block and the on-screen instruction
hardcoded `127.0.0.1:<port>`. That is correct only with LAN mode off — with LAN
mode on, `127.0.0.1` on the phone is the *phone's own* loopback, so the copied
address cannot reach the Mac, and the panel told the user to start pairing with
an address that cannot work.

**Fixed**: the wording is now a pure `PairingDetails` helper keyed on
`CompanionStatus.lan_mode`. LAN mode states the rule (use this Mac's IPv4
address) instead of naming a wrong host; loopback still names
`127.0.0.1:<port>`. Setup Guide step 2 now carries a concrete address line
instead of describing three fields with no address.

**Verified** (`IntegrationHarness/pairing_copy_check.swift`, PASS exit 0): both
branches produce the right address, the port is always present, the LAN block
does not present `127.0.0.1` as the address, and a real `NSPasteboard` write +
readback is byte-exact. `swift build`: Build complete.

Not done: no pixel-level press of the Copy button (no GUI grant); the button's
only effect is the verified pasteboard write.

## 9. Release decision
**V33: GO** — conditional only on the owner installing it. Every release gate
that can be closed without the owner's seat is closed and measured:

| Gate | Evidence |
|---|---|
| Full regression | 6671 passed, 82 skipped, 1 xfailed, **0 failed** (24:17) |
| Candidate integrity | `3d89d5f` / `5a174f3f…ba31`, manifest+digest+provenance agree |
| Immutable vault + durable mirror | 34 package/manifest/candidate tests pass; mirror verified |
| Native views | 15 views render headlessly, non-blank |
| Packaged DMG | launches its own binary/interpreter, serves dashboard, acceptance center, data-studio |
| Process teardown | SIGTERM → clean exit, no orphaned children |
| Secure credentials | Keychain round-trip + service/endpoint binding + canary-never-on-disk |

**V38: CONDITIONAL GO** — the software is complete; what remains is genuinely
owner-held:
1. Scoped AI Studio / ActionMesh credentials (the store and bound delivery exist;
   ActionMesh is simply not running on this machine).
2. Live microphone / Speech permission grant — measured `ok` for the packaged
   bundle in this run, but an interactive voice session is not exercised here.
3. Real production-schema migration — requires authorization on an isolated copy.
4. Packaged interactive acceptance by a person at the machine.

None of these is a missing implementation; each is an owner action or a
prerequisite the environment cannot supply. Nothing was installed, pushed, or
sent anywhere.

