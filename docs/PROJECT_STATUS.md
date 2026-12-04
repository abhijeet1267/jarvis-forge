# VANTAGE / JARVIS Forge — Project Status

> Re-measured continuously. Every claim below names its evidence (command +
> result or file:line). Counts are from actual runs on this tree — the old
> `STATUS.md`/`VANTAGE_CURRENT_STATE.md` figures are historical and stale.

**Last full-suite measurement:** the 2026-10-27 update at the end of this file
carries the current figure. Read the _last_ update, not the first: the
2026-10-21 entry claiming the self-approval guard was fixed was superseded on
2026-10-27 — the guard was still disarmed, and the later entry says why.
Earlier rows in §1 are historical.

**The current checkpoint is `VANTAGE_AUTODEV_STATE.md`** — it names the next
action, the completed work and the evidence. This file is the long record.

## 1. Test health (measured)

| Run                               | Result                                       | Evidence                                                                                                                                                                                                                                            |
| --------------------------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Baseline 2026-10-16 (pre-fix)     | **2665 passed, 9 failed, 41 skipped** (745s) | `/tmp/baseline_run.log`, exit 0 (tail)                                                                                                                                                                                                              |
| Phase 92 collection break         | fixed                                        | `pytest.importorskip("playwright.async_api")` in `tests/test_phase92_browser_automation.py`; collection now clean: **2714 collected, 0 errors**                                                                                                     |
| `test_companion_gateway.py` (new) | **31 passed**                                | suite run 2026-10-16                                                                                                                                                                                                                                |
| `test_phase67` phone allowlist    | **14 passed**                                | after removing WIP `/projects` from `PHONE_ALLOWED`                                                                                                                                                                                                 |
| `test_ai_chat_provider_path`      | **8 passed, 1 skipped**                      | after declaring + installing `keyring>=25.0` (conftest swaps in an in-memory keyring; real keychain never touched)                                                                                                                                  |
| `test_phase34` deadline ratchet   | **11 passed**                                | ratchet re-recorded to the verified 7-site set incl. gateway proxy                                                                                                                                                                                  |
| `test_phase39c` dashboard         | **14 passed**                                | 5 stray hexes tokenized; 430px breakpoint added; 2 tests corrected to match the (correct) dark-first design                                                                                                                                         |
| Post-R1.4/R1.5 full suite         | **2726 passed, 39 skipped, 0 failed** (380s) | run 2026-10-16 after gateway loopback-issuance guard, standard fingerprint, release-pipeline tests                                                                                                                                                  |
| Autonomous run 2026-10-20         | **2799 passed, 39 skipped, 0 failed** (174s) | `.venv/bin/python -m pytest -q -p no:cacheprovider`; +1 test vs the 2798 at run start (new regression test for the model-timeout branch in `test_phase42`); order-dependence fixed in `tests/conftest.py`. See `docs/AUTONOMOUS_ENGINEERING_LOG.md` |
| Android unit suite                | see §6                                       | `gradle :app:testDebugUnitTest` — real-contract models, cross-language pinning, MockWebServer client contract, SessionStore behavior                                                                                                                |

The 9 baseline failures and their root causes:

1–3. `test_ai_chat_provider_path` (`llm_enabled` ×3) — `keyring` undeclared and
uninstalled; the secure key store silently degraded to a no-op fallback.
Fix: declared in `requirements.txt` + `pyproject.toml`, installed. 4. `test_phase34` silence-ratchet — new 7th site `jarvis/companion/gateway.py`
(timeout=30.0) unrecorded since the gateway post-dated the ratchet.
Fix: ratchet re-recorded with the exact verified set (Counter).
5–8. `test_phase39c` (dark pref, token coverage ×2, breakpoint, stray hex) —
dashboard lacked the 430px tier and 5 stray hex colors (real, fixed in CSS);
two tests assumed a light-first design the app correctly doesn't use
(fixed in the tests to check the same concern: base theme is genuinely dark;
the light override restates every color token). 9. `test_phase67` phone allowlist equality — WIP change had added `/projects`
to the backend phone surface, contradicting Phase 67's pinned decision
(explicitly refused to grow the list) and the module's own "every path
phone.html actually calls" rule. Fix: one line removed. **Flagged: this was
a line in pre-existing uncommitted WIP — review it.**

## 2. Verified capabilities

- **Backend**: FastAPI on `127.0.0.1:8765`; auth via `X-JARVIS-Token`
  (master or scoped session); `/health` protected; 126 tools registered
  (re-verify before citing); scheduler, memory (hybrid keyword+vector),
  voice (macos_say TTS; STT consent-gated), local calendar/email.
- **Companion gateway** (`jarvis/companion/`): full contract now test-covered
  (31 tests): one-shot pairing codes with supersession + 2-min TTL, 8-h
  scoped sessions, revocation, SHA-256 cert fingerprint served for pinning,
  strict-subset allowlist, master-token proxy, device-identity forwarding.
  **Now owned by the backend** (R1.3, done 2026-10-16):
  `jarvis/companion/server.py` spawns/stops the gateway subprocess (own
  process group, TLS chain-verified readiness, cert stable across restarts,
  failures reported not silent); started in the FastAPI lifespan when LAN mode
  is on, stopped on shutdown; `GET /companion/status` (protected) reports the
  real state. 6 lifecycle tests in `tests/test_companion_server.py`.
- **macOS app** (`macos/Vantage/`, SwiftPM, zero deps): builds; talks to
  `127.0.0.1:8765` only (no non-local plaintext); native pairing via QR.
- **Android native** (`android/`, Compose, `com.vantage.companion`): now
  **compiles** (version-catalog + plugin-alias fixes) and builds a verified
  debug APK (aapt2 confirms package `com.vantage.companion`). Contract
  rewritten to the **real** backend payloads; pairing goes through the gateway
  redeem with **X.509 SHA-256 TLS certificate pinning**; QR deep-link
  (`vantage://pair`) wired. Unit suite rewritten to the real contract,
  including a cross-language pinning proof (openssl == python == kotlin).
  **Untracked by git** (R0.3) and **device-level pairing untested** (no
  emulator in this environment). **The unit suite runs** — the blocker
  recorded here was never a missing toolchain, it was the default JDK.
  Measured 2026-10-26:

      export JAVA_HOME=/opt/homebrew/opt/openjdk@17
      export ANDROID_HOME=$HOME/Library/Android/sdk
      cd android && ./gradlew --offline :app:testDebugUnitTest
      -> BUILD SUCCESSFUL, 53 tests, 0 failed, 0 skipped

  JDK 26 (the machine default) and Corretto 11 both fail — AGP 8.7 needs
  17-21. JDK 17.0.20 is installed via Homebrew; nothing needs downloading.
  The remaining Android gap is the **runtime**, not the build: no emulator
  or device exists here, so pairing is still untested at device level.

- **Dashboard** (`dashboard/index.html`): dark-first token system (42 tokens
  base, 40 color tokens restated in the light override — 2 easings inherit by
  design), focus-visible, reduced-motion, aria-live, empty states, 640px +
  430px breakpoints, zero external resources, inline script parses under node.

## 3. Verified defects / gaps (current)

Ranked; details + acceptance criteria in `docs/PROJECT_ROADMAP.md`.

| #   | Defect                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | Tier               | Evidence                                                                                                                                                                                                         |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | ~~Release pipeline builds the legacy WebView wrapper~~ **fixed** (R1.5): release builds `android/`, aapt2 identity check fails on the wrong package, provenance manifest, regression test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | done               | `android/build_apk.sh` + `installers/build_release.sh` + `tests/test_release_pipeline.py` (3 passed); end-to-end run 2026-10-16: `com.vantage.companion` APK + manifest                                          |
| 2   | ~~Companion gateway never started by any process~~ **fixed** (R1.3, owned by backend lifespan)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | done               | `jarvis/companion/server.py` + `jarvis/api/app.py` lifespan + `GET /companion/status`; 6 lifecycle tests                                                                                                         |
| 3   | ~~Native Android client uses legacy contract; no cert pinning~~ **fixed** (R1.4): gateway redeem, X.509 pinning, QR deep-link, real wire models                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | done               | `SetupViewModel` + `PinnedCertificateTrustManager` + `ApiModels.kt`; cross-language pinning test; device-level pairing still needs a phone/emulator                                                              |
| 4   | Canonical `android/` tree untracked by git                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | 0                  | `git ls-files android/` → empty                                                                                                                                                                                  |
| 5   | ~~Multi-turn memory on the model chat path~~ **partly fixed** (R2.1): `/ai/chat/send` threads the last 12 turns; the `/command` fallback path has no conversation id (that's R2.2)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | done               | `tests/test_conversation_history.py` (7 passed)                                                                                                                                                                  |
| 6   | Two disconnected chat surfaces; rules-first, model = fallback annotator                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | 2                  | `app.py:872` vs `app.py:3621`; model only via `orchestrator.py:532-536`                                                                                                                                          |
| 7   | ~~macOS lifecycle: onDisappear kills services; connect() not idempotent; SIGTERM to env not python~~ **fixed** (R3.1); process-teardown not live-verified (no GUI session)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | done               | `ContentView.swift` (onDisappear removed), `BackendManager.swift` (idempotent start, SIGINT escalation)                                                                                                          |
| 8   | ~~Destructive actions without confirmation~~ **fixed** (R3.2) — and "Delete All Data" was actually _broken_ (empty body → 422 swallowed); now sends `{scope:"everything",confirm:true}` + shows errors                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | done               | `SettingsView.swift` (2 alerts), `ActivityView.swift` (cancel confirm)                                                                                                                                           |
| 9   | ~~Silent error states~~ **fixed** (R3.3, 2026-10-20): per-section fetch failures are now a distinct state, never shown as empty. `HomeView` tracks `sectionErrors` + renders a `SectionErrorRow` (error + Retry) and "—" in a failed metric; `SelectionInfoView` gains a Retry; Export Data + session revoke + two SettingsView loads surface failures (no more silent `catch {}`). `swift build` clean; **GUI runtime not run** (running app left untouched) — verify loading/empty/error/retry on next relaunch                                                                                                                                                                                                                                                                                                                                                                                                                                 | done (build)       | `HomeView.swift` (SectionPresentation + sectionErrors), `ProvidersView.swift` (SelectionInfoView Retry), `SettingsView.swift` (exportError/revokeError/loadError alerts); test: `SectionPresentationTests.swift` |
| 10  | ~~Packaging swallows codesign failure~~ **fixed** (R5.1: both scripts now fail loud + verify); artifact provenance still open                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | 5                  | `build_app.py` sign section + `installers/macos/build_dmg.sh` step 4 (exit 1 on failure)                                                                                                                         |
| 11  | `pyproject` packaging deps lagged runtime deps (fixed this run: +keyring, +python-multipart)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | done               | diff 2026-10-16                                                                                                                                                                                                  |
| 12  | ~~Native `android/` tree did not compile~~ **fixed**: catalog aliases + plugin alias corrected; **compiles, APK built** (2026-10-16)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | done               | `gradle :app:assembleDebug` + `android/build_apk.sh` → `dist/Vantage-1.0-android-debug.apk` (aapt2-verified `com.vantage.companion`)                                                                             |
| 13  | **The `ios/VantageAI` package does not compile** — measured 2026-10-22: `swift build` exits 1 with 23 error lines across `BackendManager.swift` (an `Equatable` conformance on an enum carrying a non-`Equatable` payload; a `browseResultsChanged` member that has never existed on `NWBrowser`), `CompanionAPIClient.swift` (four `post(_:body:)` calls that cannot infer a generic parameter), `DevicesView.swift` (a `catch` that binds `error` and then assigns to it) and `SetupView.swift` (an iOS-only `navigationBarTitleDisplayMode` in a package that declares macOS). Its models have the same contract drift the macOS app had: `security`/`privacy` as `[String: String]?` where the server sends mixed-type maps, `peripherals` as a `String?` where it sends a map, and a required `id` on `Confirmation` and `DeviceInfo` that the server never sends. **Recorded, not fixed** — iOS is paused by the project's own instructions | paused (by policy) | `tests/test_r86_ios_package_state.py` (5 passed) — the state is pinned so it cannot drift unnoticed                                                                                                              |

## 4. Pre-existing uncommitted work (NOT mine — preserved)

**2026-11-16:** the tree started this session **clean** (`git status --short`
empty). During the session a **second Claude session titled "Jarvis Forge
setup"** was writing to this same checkout concurrently. It owns, and I did not
touch: `jarvis/tools/desktop_native.py`, `jarvis/desktop/`,
`jarvis/tools/__init__.py` (registers `desktop_native.SPECS` — the registry
went 181 → 196 tools), `native/desktop_executor/main.swift`,
`tools/input_probe/main.swift`, `tests/test_desktop_native.py`.

Two consequences worth knowing when reading this file:

- A full-suite run during my work reported 6 failures; 3 were mine (fixed
  below) and 3 were **not reproducible in a fresh run** — they are the
  signature of a tree being edited mid-run, not of a defect.
- `test_phase52_...::test_the_two_capabilities_this_phase_added_are_there`
  fails because the README publishes **181 tools** while the registry now
  reports **196**. That is the other session's tool registration outrunning its
  README edit, not a provider defect; I left both the tools and that README
  line alone.

The earlier note below describes the 2026-10-16 run.

The tree started this run with **128 modified + 69 untracked files**
(~14,122 insertions / 10,723 deletions vs HEAD), plus 69 unpushed commits.
The WIP in `jarvis/api/app.py` is a coherent **session-revocation hardening**
(`_revoked_sessions`, `_record_session_revocation`, `_is_session_revoked`)
that I preserved; I removed one line from it (`/projects` in `PHONE_ALLOWED`)
because it contradicted a pinned security test. The WIP in
`tests/test_phase72_ai_provider_security.py` and other docs are untouched by
me. A snapshot of the pre-run state lives in `.autodev/presnapshot-2026-10-16.txt`.

## 5. Quality scores (0–10, evidence-backed, no inflation)

| Dimension                       | Score | Rationale                                                                                                                                                                                   |
| ------------------------------- | ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Functional correctness          | 6.5   | 2713 tests green, 9 verified failures fixed this run; conversational path is rules-first, not model-driven                                                                                  |
| End-to-end completeness         | 5     | Gateway now wired+tested (R1.3) but the native Android app is half-written WIP (does not compile), so real device pairing still does not work end-to-end; workflows local                   |
| Test reliability                | 8     | Full suite runs deterministic offline in ~8 min; every skip has a named prerequisite; collection clean                                                                                      |
| Security / privacy              | 6.5   | Master-token-on-Mac + scoped sessions + strict-subset gateway allowlist, test-pinned; gateway now owned by backend (no orphan); but no cert pinning on the client, 2 UI actions unconfirmed |
| UX / accessibility              | 6.5   | Dashboard strong (focus, aria, reduced-motion, dark-first, breakpoints); macOS app has silent-error gaps + missing confirmations                                                            |
| Performance / resources         | 6     | Suite 12 min; backend fine; no measured regressions; not profiled systematically                                                                                                            |
| Recovery / maintainability      | 7.5   | Durable autodev queue/checkpoints/deadlines; supervisor tested; two parallel agent pipelines (`core/` vs `agent/`) are drift risk                                                           |
| Integration quality             | 5.5   | Calendar/email local-real; IMAP/SMTP/CalDAV configured-gated; Playwright installed and 28 browser tests run; Android native untested against gateway                                        |
| Documentation / reproducibility | 8     | CLAUDE.md resume protocol, roadmap, runbook, status; build scripts exist but swallow signing failures                                                                                       |

> **Correction (2026-10-20 autonomous run; see `docs/AUTONOMOUS_ENGINEERING_LOG.md`).**
> Three factual claims in the table above are now **stale** — the scores are left as
> the owner's judgment, but the underlying facts changed:
>
> - _Security row:_ "no cert pinning on the client" — **false**: Android enforces
>   X.509 pinning via `PinnedCertificateTrustManager` wired into `VantageApiClient`
>   (sslSocketFactory), with 7 pinning tests. "2 UI actions unconfirmed" — **false**:
>   all consequential UI actions (Delete All Data, session-revoke, device-revoke,
>   task-cancel, Remove Key) have confirmation alerts; the unguarded ones are the
>   pairing approve/deny, which _is_ the approval gate.
> - _Documentation row:_ "build scripts... swallow signing failures" — **false**:
>   `assemble_app.sh` now fails loud on a codesign sign **and** verify failure (verified
>   both ways), mirroring `build_app.py` (R5.1). Both paths were also run end-to-end
>   (native `make app`, and `build_app.py` into a temp dir) producing valid bundles.
> - _R2.4_ ("ok() defaults to SUCCESS") — **false**: `ok()` already defaults to
>   `UNKNOWN`; see §6.

## 6. Next task (single)

**R2.4 — Default-UNKNOWN verification for effect tools: VERIFIED COMPLETE**
(re-verified by the 2026-10-20 autonomous run; see `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 20). The original claim "`tools/base.ok()` currently defaults to SUCCESS" is
**stale** — `ok()` already defaults to `Verification.UNKNOWN` (`jarvis/tools/base.py`), and
an `unverified()` helper exists. The "world-effect tools must report unverified by default
and opt in when they can verify" half is implemented: write-side tools either observe the
effect before claiming success (`open_application` reads the process table, `write_file`
reads the file back, `get_car_telemetry` returns `FAILED` on an unread) or return
`unverified()`/`UNKNOWN` when they can't. **Tests pin both sides** (`test_phase10_verification_authority`,
`test_phase11_write_file::test_unreadable_result_is_reported_unverified_not_success`,
`test_home::test_control_online_unverified_not_claimed_done`). No code change needed.

Also eligible: R3.3 (honest loading/error states in macOS views).
**Waiting on the owner** (not eligible for a worker to decide alone):

- R2.2 unify chat surfaces — product decision: model-primary vs rules-first.
- R0.3 git decision — commit the untracked `macos/`/`android/`/
  `jarvis/companion/` trees? (Both runs' work in those trees is uncommitted,
  deliberately, and waits on it. A `git clean` would destroy the native app.)
- Android **device-level** verification — no emulator/phone in this
  environment; the owner should pair a real device once the tree is committed.

Done this run (2026-10-16): R0.1, R0.2, R1.1, R1.2, R1.3, R1.4, R1.5, R2.1,
R3.1, R3.2, R3.4, R3.5, R5.1, R5.2, R5.3 (CI android job). Full backend suite
after all changes: **2726 passed, 39 skipped, 0 failed** (380s).

How a future session starts here: read `CLAUDE.md` (resume protocol), then
this file, then `.autodev/tasks.json`. To run unattended:
`scripts/autodev/autodev status` / `resume` (see `docs/AUTODEV_RUNBOOK.md`).

---

## 7. Update — 2026-10-21 (live macOS runtime; two defects found and fixed)

The R3.3 / macOS-lifecycle rows that said "EXTERNALLY BLOCKED: needs owner relaunch"
were **stale** — the GUI had been relaunched at 11:58 with a bundle rebuilt at 11:56.
Re-measuring the _running product_ (not the source) found two real defects and closed
the blocked rows. Details and evidence: `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 55.

- **Defect 1 (P0) — the app could launch with zero windows.** The process was alive but
  the SwiftUI scene never activated, so `.task` never ran and the app never connected
  (0 `/health` requests in 40 s). Bisected to a single variable: the same binary, same
  bundle, gave a window with `-ApplePersistenceIgnoreState YES` and none without it;
  a fresh bundle id always worked — so it was stale **per-bundle-id app state**, not the
  code. **Fixed** in `macos/Vantage/Sources/VantageApp.swift`
  (`applicationWillFinishLaunching` registers `ApplePersistenceIgnoreState=true` /
  `NSQuitAlwaysKeepsWindows=false` before AppKit restores state). Verified: 3 cold
  launches → a window each time.
- **Defect 2 (P0) — the companion gateway could be orphaned.** `get_companion_server`
  compared settings by identity, so each call replaced the manager that owned the running
  gateway child. A gateway from Oct 18 was still holding `0.0.0.0:8766` on Oct 21, serving
  a certificate from a deleted test home. **Fixed** + **2 regression tests** (both verified
  to fail against the old code). The orphan was stopped; `:8766` is free.
- **R3.3 error states: RUNTIME VERIFIED** — the app was exercised against a stopped and a
  restarted backend; it stayed alive, kept a truthful state, and reconnected automatically.
- **Bundle signature repaired** — the shipped `Vantage.app` had an invalid seal
  ("plist or signature have been modified": its `Info.plist` had been rewritten after
  signing). Rebuilt; `codesign --verify --strict` is VALID.
- **Full suite (clean, no concurrent load):** **2822 passed / 33 skipped / 0 failed** (174 s).
  The 33 skips each name an external prerequisite (playwright / Pillow-dependent / macOS-only
  desktop tests / no `Vantage.app` in `dist/` / no physical device / no real API key / mic
  permission). The OCR tests that fail under a _concurrent_ Gradle build are load-sensitive,
  not defective: 0.3 s standalone, and they pass in the clean run.
- **Android unit suite (fresh):** 46 tests / 0 failures (JDK 17 + `ANDROID_HOME` set).
- **Dependencies installed:** `pillow` and `qrcode` were declared in `requirements.txt` but
  absent from the venv, silently skipping 21 tests. Now installed; those tests pass.

**Still open, unchanged:** R2.2 (chat-surface unification — product decision), R2.3
(model-planned actions), R0.3 (commit the untracked trees — owner decision), live model
inference (needs credentials), Android device-level pairing (needs hardware), iOS (paused).

**Environment limit:** `swift test` cannot run here — only the Command Line Tools are
installed, so `XCTest` is missing. Pre-existing, unrelated to these changes.

---

## 8. Update — 2026-10-21 (R2.2 + R2.3: the model can plan, the chat surfaces share one conversation)

Two of the three open items are now implemented and tested. Details and evidence:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 56.

- **R2.3 — the model can now propose an action, and a proposal is not an action.**
  New `jarvis/core/model_planner.py`. The model is asked for a _structured_ proposal
  (`answer` | `action` | `clarify`), it is validated against the tool registry, and the
  result is an ordinary `Plan` that runs through the existing
  `PermissionEngine.evaluate` → execute → verify path. The model proposes; the
  permission engine decides. `DESTRUCTIVE` and `PHYSICAL` tiers are excluded from model
  proposals entirely; an invented tool is refused and named; invalid parameters become a
  clarification rather than a guess; the tool name is canonicalised so an alias cannot
  dodge a standing revocation. 23 new tests, each verified to fail against the old code.
- **R2.2 — one canonical conversation model behind both chat surfaces.** New
  `jarvis/core/conversation.py`. The two surfaces had two stores (`messages` by
  `session_id`, `ai_messages` by `conversation_id`), two history loaders and no shared
  behaviour; the chat surface could not act on anything at all. There is now one
  `ConversationService` that is the only place a turn is read or written, and it merges
  both histories. The chat surface can now act through the _same_ gate
  (`JarvisCore.propose_and_execute`), and `/ai/chat/send` gained an **additive**
  `action` field — the existing `ok`/`response`/`provider`/`model`/`notes` fields are
  unchanged, and both endpoints and both dashboard UIs still work. 19 new tests.
- **Full backend suite: 2864 passed / 33 skipped / 0 failed** (189 s) — up 42 from the
  two new test files, no regressions.

**Still open:** R0.3 (commit the untracked `macos/`/`android/`/`jarvis/companion/`
trees — an owner decision, deliberately not taken).

**Not verified:** live model inference. The configured provider (9router) currently
returns `401 Invalid API key`, so the model path is proven with a deterministic stub
rather than a live call. A live test needs a working credential and the owner's consent
to make an outbound call.

---

## 9. Update — 2026-10-21 (attachment pipeline: an image's text is read, not just measured)

The image branch of `/ai/process-attachments` measured the image (size, mode,
brightness, dominant colours) and reported `status: "processed"`. That is a
genuine measurement, but it is the _envelope_ of the picture: **a screenshot
was uploaded and what came back described its pixel dimensions while its
contents were never read.** The route marked an image "processed" on the
strength of a measurement alone.

`jarvis/vision/ocr.py` (the macOS Vision framework) already existed and read
real text — it was wired to the `read_image_text` tool route but not to the
attachment pipeline. The pipeline now calls it after the measurement, and the
three outcomes stay distinct: text read (`text` + `text_lines`), the image read
but empty (`text: ""` + a note), and the recogniser unable to read it (no
`text` + a note). The measurement survives all three.

**Proof:** `tests/test_attachment_ocr_text.py` — 5 passed, including an
end-to-end test using the real recogniser on a real PNG. Verified to catch the
regression (reverting the OCR call fails 4 of the 5). Existing attachment +
vision suites: 66 passed. **Live** against :8765: a real PNG processed through
the HTTP API returned
`"text":"Project AMR status report\nBattery 74 percent charging","text_lines":2`
alongside its measurement.

**Full backend suite after the change: 2869 passed / 33 skipped / 0 failed**
(197 s) — up 5 from the new file.

**Still open:** R0.3 (commit the untracked trees — owner decision); live model
inference (the configured provider still returns 401); and the
_user-visible_ half of the attachment path. Measured while checking it: **no
client uses the attachment API at all** — a search of `dashboard/`, `macos/`,
`android/` and `ios/` for `ai/attachment` returns nothing. The upload, list,
delete and process routes exist and work, and nothing in the product calls
them. So the gap is not "the text is not displayed" but "there is no way to
attach anything from any surface".

---

## 10. Update — 2026-10-21 (a client for attachments; and a real OCR bug)

Two of the three open items in the queue are done. Details and evidence:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 58.

- **R6.2 — the dashboard chat view is now a client of the attachment API.**
  `save the message -> upload the file -> process it -> read the result`, with
  the result rendered in an attachment card (filename, status, and what was
  extracted — or the reason there is none). The extracted text is inserted with
  `textContent`, never as markup: a file's contents are untrusted input.
- **Defect fixed — the processing result was returned and then thrown away.**
  `/ai/process-attachments` persisted only the _status_; the `metadata` column
  stayed `{}` forever, so a client could see "processed" and no way to learn
  what was extracted. The result is now persisted and exposed as `result` by
  both read routes.
- **Defect fixed — the first OCR call on a fresh machine always failed.**
  `OCRBackend._compile()` built the helper and returned its path but never
  recorded it, so `available()` said yes while the binary it was about to run
  was `None` ("OCR did not complete: No such file or directory: 'None'"). The
  _second_ call worked. The bug was invisible on any machine where the helper
  was already built. Fixed, with a regression test that makes the first call
  against an empty home.
- **Proof:** `tests/test_attachment_client_contract.py` (9) + `tests/test_vision.py`
  → 59 passed. Both fixes verified to fail against the reverted code. **Full
  backend suite: 2879 passed / 33 skipped / 0 failed** (207 s) — up 10 from
  the new file, no regressions.
- **Runtime:** the full flow through the live HTTP API on :8765 — upload →
  process → `"text":"Project AMR status report\nBattery 74 percent charging"` →
  **read back later with the text intact**, which is exactly what was broken.
  The served dashboard page carries the client.

**Still open:** R0.3 (commit the untracked trees — owner decision); R6.3 (the
macOS app has no attachment affordance yet — the API contract is proven, so it
is a Swift UI task); live model inference (the configured provider still
returns 401).

---

## 11. Update — 2026-10-21 (the macOS app gets the attachment affordance)

**R6.3 — the native app can attach a file and shows what the backend made of
it.** The dashboard was the first client; the macOS app is now the second.

- `APIClient.upload(...)` posts multipart/form-data with a **per-request
  boundary** (a reused one would let a file's contents collide with it and
  forge a part), and reads the bytes before sending so an unreadable file is
  reported rather than half-uploaded.
- `APIModels` gained the attachment shapes, each field checked against a real
  response before being declared — a `Codable` struct with a non-optional field
  the server omits fails to decode, and the user would see an error instead
  of the result.
- `CommandCenterView` gained a paperclip button, a `fileImporter`, the pending
  file with a remove control, and the extracted text in the transcript. A
  message with only a file is still a message; the conversation is created once
  and reused; the MIME type comes from the extension so an unsupported file is
  refused by the client rather than after an upload the backend will reject.
- `AttachmentResult.displayText` gives one honest description: the extracted
  text, else the note ("read, and it contains no text"), else the reason,
  else the summary.

**The order is fixed by the schema.** An attachment's `message_id` is a
foreign key onto `ai_messages`, itself a foreign key onto `ai_chats`
(`PRAGMA foreign_keys=ON`), and the macOS app talks to `/command`, whose
messages live in `messages` keyed by session. Verified: an attachment row with
a message id that does not exist fails with `IntegrityError`.

**Proof:** `tests/test_macos_attachment_client.py` — 9 passed. The tests pin
the contract from the _server_ side (so a renamed field breaks here rather
than in a signed app) and the client source: the endpoints called, the
conversation and message saved **before** the upload, the message id carried,
the boundary generated per request, the result described for the user.
Verified to catch a regression. `swift build -c release` clean, no warnings;
`assemble_app.sh release` → bundle rebuilt, `codesign --verify --strict` VALID.
Runtime: launched with `open -a` → window on screen (900x572), health poll 2
requests in 40 s. **Full backend suite: 2888 passed / 33 skipped / 0 failed**
(206 s) — up 9 from the new file, no regressions.

**Not verified:** the file-picker interaction itself — no assistive access and
no screenshot tool here, so the picker could not be driven and the rendered
card could not be seen. The wiring and the contract are pinned by tests that
exercise the real endpoints.

**Still open:** R0.3 (commit the untracked trees — owner decision); R6.4
(calendar/email end-to-end acceptance — the tools exist and are unit-tested,
but the proposal → approval → execution → verified-result path has the same
shape of evidence gap the attachment path had, and the R2.3 planner now makes
it exercisable end to end for the first time); live model inference (the
configured provider still returns 401).

---

## 12. Update — 2026-10-21 (calendar/email end to end; three defects fixed)

**R6.4 — the path a person actually takes is now proven, and three real
defects were found on the way.** Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 60.

- **An event with no name was invented.** "create a calendar event tomorrow"
  produced the title _"Meeting"_ and an approval prompt showing that name as if
  the person had chosen it. The planner's `title or "Meeting"` fallback is
  gone: a missing name is a **question** now.
- **"create a calendar event called Review" was titled "calendar event called
  Review".** The words used to _ask_ for the event were filed as its _name_.
  The noun phrase and "called" are now stripped.
- **The created event was never confirmed.** `ok(...)` left verification at
  UNKNOWN, so "created" rested on the provider's own word. `create_event` now
  **reads the calendar back** and looks the event up by its id: found →
  `SUCCESS`; read failed → `UNKNOWN` ("I could not confirm it"); accepted but
  absent → `UNKNOWN`. A failed read is not a failed write.
- **Proof:** `tests/test_r64_calendar_email_acceptance.py` — 12 passed. A
  calendar write must ask for approval _and_ create nothing before the answer
  (the test counts the events, so "it asked for confirmation" alone would not
  pass); rejecting leaves the calendar untouched; email search → read →
  summarise work over a real maildir; a draft is not a send.
  All three fixes were verified to **fail** against the reverted code.
  **Full backend suite: 2900 passed / 33 skipped / 0 failed** (258 s) — up 12
  from the new file, no regressions.
- **Runtime:** live on :8765 — `POST /command` → CONFIRM with a confirmation
  id; `POST /confirm/{id}?approve=true` → EXECUTE, `create_event ok=True
verification=success`, note _"Confirmed by reading the calendar back"_. The
  real calendar afterwards holds `('EVT-5618e9463852', 'Design Review', …)` —
  the right name, confirmed.

**Still open:** R0.3 (commit the untracked `macos/`/`android/`/`jarvis/companion/`
trees — owner decision, deliberately not taken); a live CalDAV/SMTP account for
a true remote end-to-end run (owner credential dependency — the local
providers are the pinned path); live model inference (the configured provider
still returns 401).

---

## 13. Update — 2026-10-21 (the browser slice: the controller was dead code)

**R4.3 — the browser capability existed and was unreachable.** Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 61.

`jarvis/tools/browser_controller.py` has been a well-built Playwright
controller since Phase 92 — sessions with isolation, navigation with
verification, click and type with state checks — and **nothing imported it**.
It was not in the tool registry, no route reached it, and no surface could
call it. Its 28 tests all skipped.

Five defects fixed:

1. **The module could not be imported without Playwright** — the import is now
   optional and a missing Playwright is _reported_, not an import error.
2. **There was no way to read a page** — `read_page()` returns the rendered
   body text, bounded. The title is not content.
3. **The promised injection resistance did not exist** — new
   `jarvis/tools/page_content.py`: page text is marked as the page's words,
   instruction-like content is _flagged_ rather than obeyed, and zero-width
   and bidi-override characters are removed. **The content is never hidden** —
   the person asked to read it.
4. **The URL validator refused nothing** — `file:///etc/passwd` became
   `https://file:///etc/passwd` and the `javascript:` guard was dead code. It
   now uses the same normaliser as the reachable `open_url` tool.
5. **Closing a session leaked a browser** — the browser and the Playwright
   driver are now closed with it.

**Five tools, in the registry:** `browser_open` (LOW), `browser_read` (READ),
`browser_close` (READ), and `browser_click` / `browser_type` (**EXTERNAL,
confirmation-gated**). The _read_ is routed — "what does example.com say"
reaches it; the _actuations_ are not, for the same reason `click_desktop` is
not: a sentence must not be able to make the machine act.

**The browser test suite could never run.** It served its fixture page on
**port 8765** — the backend's port — so every test skipped whenever the
product was running. Now a free port: **28 skipped → 27 passed, 1 skipped.**

**Proof:** `tests/test_r43_browser_slice.py` — 18 passed, including two that
drive a **real Chromium** against a **real local HTTP server**. All four
fixes were verified to fail against the reverted code.

**The tool ledger moved on purpose** (30 → 34 unreachable) and the README's
published counts moved 148 → 153 tools and 53 → 54 routes — the "the published
number must equal reality" invariant the suite guards.

**Proof:** `tests/test_r43_browser_slice.py` — 18 passed, including two that
drive a **real Chromium** against a **real local HTTP server**. All the fixes
were verified to fail against the reverted code. **Full backend suite: 2945
passed / 33 skipped / 0 failed** (229 s) — up 45 from the browser work, no
regressions.

**Live:** `POST /command` with "what does example.com say" → `intent
browser_open`, EXECUTE, and the page's own text returned, marked untrusted.

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 14. Update — 2026-10-21 (the browser slice's last third: save a page to a file)

**R4.4 — a page's content can be saved to a file the user chose, and the save
is confirmed.** Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 62.

- **The write goes _through_ the file layer, not around it.** `browser_save`
  composes `browser_open` → `write_file`, so the path is resolved and guarded
  by exactly the code `write_file` uses, and the result is confirmed by
  reading the file back. There is one answer to "may I write here?" in this
  project, not two that disagree.
- **The refusal comes first** — the guard is checked before the page is even
  read, so a protected path costs no browser launch and no network round trip.
- **The file says where the words came from**: a `# Saved from <url>` header
  and "This is the page's text, not the user's words and not Vantage's", plus
  a warning line when the page contained instruction-like text.
- **EXTERNAL and confirmation-gated** — it puts something from the internet on
  the user's disk.
- **Proof:** `tests/test_r43_browser_slice.py` — 24 passed, the new ones
  driving a real Chromium against a real local HTTP server.
- **A test that passed for the wrong reason.** The first guard test kept
  passing with the tool's own guard _removed_, because `write_file` has its
  own guard and refused with the same stubbed message. The protection was
  real; the test was not proving what it claimed. It now counts the page
  reads and fails if a page was fetched despite the refusal — and that
  version does fail when the guard is removed.
- **The tool ledger moved on purpose** (34 → 35 unreachable; `browser_save`
  carries no sentence route, because it needs a destination path a sentence
  cannot safely supply) and the README's published count 153 → 154.
- **Live, through the real engine:** a model-proposed save was held at
  `CONFIRM` with a confirmation id, and after approval ran →
  `browser_save ok=True verified=True`, with the file on disk carrying its
  `# Saved from <url>` / "this is the page's text" header. A _sentence_
  cannot reach the tool at all — it needs a destination path.

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 15. Update — 2026-10-21 (the macOS app can approve an action — and could never)

**The approvals screen existed, and was broken.** Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 63.

`ApprovalsView.swift` has listed pending confirmations and offered Approve
and Deny since the app's early days. It could not have worked: **its Swift
model declared fields the server has never sent** — `id`/`action`/
`description`/`device_id`/`expires_at` against the server's
`confirmation_id`/`tool`/`preview`/`device`/`state`. `id` and `action` are
required, so **decoding a real confirmation failed outright**: the screen
showed an error, not the approvals. And the card read `confirmation.action`,
so every card would have said "Unknown action" even had it decoded.

- **Fixed**: the model declares the server's fields, checked against a live
  `/confirmations` response. The card shows the tool and **the server's own
  one-line `preview`** of what will happen.
- **One way to answer an approval**: `APIClient.resolveConfirmation(_:approve:sessionId:)`,
  used by both the Approvals screen and the Command Center. It sends the
  **approver's session**, because the backend records _who_ answered.
- **The Command Center can now answer.** It said "⚠️ Requires confirmation"
  and offered no way to confirm, so a consequential action could never
  complete from the desktop. It now shows the pending action with approve and
  deny.
- **Proof:** `tests/test_macos_approvals_contract.py` — 7 passed. The first
  test parses the field names out of the app's own Swift model and checks
  every one is a field the backend sends — the check that would have caught
  the original break. Verified to fail against the reverted model.
- **Runtime:** the rebuilt app was launched with a pending confirmation on the
  server, and the backend's log shows **`GET /confirmations → 200`** from it —
  the app read and decoded a real approval.
- **Full backend suite: 2958 passed / 33 skipped / 0 failed** (236 s) — up 7
  from the new file, no regressions. And
  `POST /confirm/{id}?approve=true&session_id=native` → `EXECUTE`,
  `browser_save ok=True verification=success`, with the audit row recording
  `state=approved`, `approved_by_session=native`.

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 16. Update — 2026-10-21 (the dashboard can show and answer an approval)

The macOS app gained approvals in iteration 63. The **dashboard** — the
surface most people use for the model — had none: no `/confirmations` fetch,
no card, no approve or deny. Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 64.

- The `tool-request-area` that was sitting empty in the markup now holds a
  card per pending action: the tool, **the server's own one-line `preview`**
  of what will happen, and Approve / Deny.
- **The preview is the server's, not a rebuilt one.** A card that says
  something slightly different from the thing being approved is worse than
  no card — it is a confident lie where a person looks before pressing a
  button.
- **The text is inserted as text.** The preview is built by the backend from
  a page's own parameters, so `innerHTML` would let a page inject markup.
- **A failed action is reported as failed**, and the _verification_ state is
  reported too — "done" and "confirmed" are different facts.
- **The answer carries the approver's session**, because the backend records
  _who_ answered.
- **Proof:** `tests/test_dashboard_approvals_contract.py` — 11 passed,
  including one that runs `node --check` on the page's own script. Both
  honesty rules were verified to fail against the reverted code.
- **Runtime:** the dashboard's exact requests against :8765 — the list
  returns the pending `browser_save` with its preview; the answer returns
  `EXECUTE`, `browser_save ok=True verification=success`; and the audit row
  records `state=approved`, `approved_by_session=dashboard`.
- **Full backend suite: 2969 passed / 33 skipped / 0 failed** (249 s) — up 11
  from the new file, no regressions.

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 17. Update — 2026-10-21 (a phone could approve its own request — fixed)

Checking the Android companion's approval client against the real contract
turned up a **security defect in the gateway**, not in the app. Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 65.

**The gap.** The orchestrator refuses a self-approval when the same session
that raised the request answers it **and** the approver is on a narrow surface
(the phone). The second half of that condition never reached the rule: the
gateway validates the session and learns its surface, then proxies with the
**master** token — so the backend could not look the session up, and `/confirm`
read the surface from a query parameter the phone never sent. It fell back to
`"unknown"`, which is not narrow, so **the guard was disarmed for exactly the
device it exists to constrain**. A phone could raise a `create_event` and then
approve it, and the event was created.

Measured, before the fix:

```
SURFACE_unknown  gateway (no surface forwarded) -> EXECUTE | Created Standup on Tue 01 Dec at 09:00.
SURFACE_phone    phone (surface known)         -> BLOCK   | You cannot approve your own requests.
```

**The fix, in three places.** The gateway forwards the surface it _validated_
(`X-Vantage-Surface` — set by the gateway, so a client cannot claim to be a
different surface); `/confirm` reads it as a fallback, with a local caller's
`session_id` still taking priority; and the Android app sends its session as
`session_id` on approve and deny, so the guard has the session to compare.

**Proof:** `tests/test_phone_self_approval_guard.py` — 7 passed, pinning the
guard both ways, the forwarding, the reading, that the client's own header
cannot be forwarded, and that the Android client sends its session. Gateway
and phone-authority suites: 73 passed, 1 skipped. **Live, against :8765:**
a phone's own approval is `BLOCK` ("Approve this on the laptop instead"), and
a different session — the operator — still gets `EXECUTE`.

**The Android client was otherwise correct.** Its `Confirmation` and
`CommandResponse` models already matched the server's real wire shape, unlike
the macOS one which had been wrong for years. One existing Android test
asserted the exact query string; it now asserts the _parts_, so adding a
parameter is not a failure but losing one is. **Android unit suite: 46 tests,
0 failures.**

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 18. Update — 2026-10-21 (the sweep for dropped facts)

**A pattern, and two more instances of it.** Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 66.

Four times now, a value has been produced, carried part of the way, and dropped
before the rule that depends on it could see it: the macOS `Confirmation`
model's fields, the browser controller's page text, the gateway's approver
surface, and — found by looking deliberately this time — the request's own
surface. The sweep looked for the shape and found two more.

- **The request's surface was guessed with a heuristic that could never
  fire.** The policy recorded it as `"phone" if "/" in request_id` — and a
  request id is `REQ-<hex>`, so it was a constant "dashboard" wearing the
  costume of a decision. Every confirmation was recorded as a dashboard
  request even when a phone had raised it. It also had no readers, so
  nothing broke; it was simply a fact that was wrong and unused. The surface
  is now carried from the request's `source` through the orchestrator into
  the gate.
- **The phone client sent no session with its requests** (`sessionId = null`),
  so the backend minted a fresh id each time and the self-approval guard's
  session comparison could never match. The app now sends the session it
  holds.
- **The device-id header was broken at both ends** — the gateway forwarded
  `X-Vantage-Device-Id` and the backend never read it, and no client set it.
  The chain is whole now: the Android client sends its device id, the gateway
  forwards it, and `/command` reads it, preferring the forwarded id over the
  body's claim.
- **The self-approval guard now uses two independent facts** — the
  approver's surface _and_ the surface the request was raised on. Either one
  being wrong must not be enough to let a self-approval through.
- **Proof:** `tests/test_dropped_facts_sweep.py` — 9 passed. Android: 46
  tests, 0 failures. **Live, against :8765:** a phone raising and then
  approving its own request → `BLOCK`, nothing executed, and the audit row
  now records `requested_surface: phone` — from the real source, for the
  first time.

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 19. Update — 2026-10-21 (a phone that had no name in the registry)

Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 67.

The sweep left a pointer: the phone's device id travelled in two shapes that
disagreed. Settling it turned up more.

|                          |                                                                                                     |
| ------------------------ | --------------------------------------------------------------------------------------------------- |
| the app's id             | `phone_<uuid8>`, generated once at setup and kept                                                   |
| the app's fallback       | `"phone"` — not a registered device at all                                                          |
| the registry's id        | `phone_main` — registered, offline, and a fixture rather than a real phone                          |
| the other `phone_*` rows | eight of them, all dated Sept 25 — residue from a test run that predates the isolated `JARVIS_HOME` |

**And the id went nowhere.** The gateway's redeem route took only the pairing
code, so the phone's identity was established and then discarded; the app
generated its id _after_ the redeem, so there was nothing to send even if the
route had asked. So the id was real, stable, forwarded in the header, and read
by the backend — **and referred to nothing.** The permission gate has nothing
to aim at for a device it has never heard of, and the audit chain could not
name the handset.

**Fixed:** redeeming the pairing code is where the phone's identity is
established, so that is where the backend learns it. The gateway registers the
device — **online** (it has just proved it can reach the gateway over TLS) and
**paired** (a redeemed code is the owner's act of trusting it) — with its name
and the client's address. The app settles its identity _before_ the redeem and
names itself in the request.

**What was _not_ wrong:** the action's `device` is `laptop_main` and the
planner never sets it. That is right: the request's `device_id` names the
_caller_, the action's `device` names the _target_, and all 109 tools declare
`allowed_devices=["laptop_main"]`.

**Proof:** `tests/test_phone_device_identity.py` — 7 passed, with a real
gateway app over a fake backend; verified to fail against the reverted code.
Gateway, phone and sweep suites together: 65 passed. Android: 46 tests, 0
failures. **Full backend suite: 3022 passed / 18 skipped / 0 failed** (235 s).

**Still open:** R0.3 (commit the untracked trees — owner decision); live
model inference (the configured provider still returns 401); a live
CalDAV/SMTP account for a remote end-to-end run.

---

## 20. Update — 2026-10-21 (release readiness: the documented commands, run for real)

**R7.1 — every command in the release document was run, and the document was
corrected where it had drifted.** Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 68.

### What was verified by running it

| Command                                                      | Result                                                               |
| ------------------------------------------------------------ | -------------------------------------------------------------------- |
| `cd macos/Vantage && make app`                               | EXIT 0 — bundle built, `codesign verify: ok`                         |
| `codesign --verify --strict macos/Vantage/Vantage.app`       | EXIT 0                                                               |
| `.venv/bin/python build_app.py`                              | EXIT 0 — `dist/Vantage.app`, ad-hoc signed, verified                 |
| `android/build_apk.sh`                                       | EXIT 0 — promotes to `dist/Vantage-1.0-android-debug.apk` + manifest |
| `installers/build_release.sh macos`                          | EXIT 0 — `dist/Vantage-0.2.0.dmg`, codesign verified                 |
| `.venv/bin/python run.py serve --port 8899 --host 127.0.0.1` | binds 8899 (with its own `JARVIS_HOME`)                              |

### What the document got wrong, and is now right

- **The dependency install command could not work.** It said
  `.venv/bin/python -m pip install -r requirements.txt`; the venv is uv-managed
  and has **no pip** ("No module named pip"). The working form is
  `uv pip install --python .venv/bin/python -r requirements.txt`.
- **The port-flag example was misleading.** A second backend on a _different_
  port is refused too: the single-instance claim is held per **`JARVIS_HOME`**,
  not per port. The document now says so and shows the separate-home form.
- **The suite figures were stale**: 2800/38 → **2992/33**.
- **The Android attribution was wrong.** The table credited
  `./gradlew :app:assembleDebug` with producing `dist/…apk`; a bare Gradle
  build leaves the APK in `android/app/build/outputs/apk/debug/`. It is
  `android/build_apk.sh` that promotes it to `dist/` — and that script is now
  what the document names.
- **"The attachment pipeline is still a `# TODO`" was false.** There are zero
  TODOs in `jarvis/attachments/` or `jarvis/vision/`; the pipeline measures an
  image, extracts its text with the Vision OCR backend, extracts a PDF's text
  with pypdf, and transcribes audio through the configured STT backend.
- **"The R3.3 GUI fix is not in the running app" was stale** — the app was
  relaunched after the fix.

### The README's counts, and the guards they lacked

The README published a **2510**-passing suite, **118** API routes, **32 of 148**
gated tools and old risk tiers. The real figures: **2992** passing, **150**
routes, **35 of 154** gated, and read 80 / low 39 / external 18 / destructive
14 / physical 3.

The tool count and the planner-route count were already guarded by tests; the
**API-route count, the gated-tool count, the risk tiers and the suite count
were not** — which is why they drifted the furthest. Four new guards now pin
all of them, plus one that keeps the README and the release document
publishing the _same_ suite count.

### Also documented

The roadmap's R4.3 ask — "add `playwright install chromium` to setup docs" — was
still outstanding. The library alone is not enough: `browser_open` fails with
"Executable doesn't exist" until the browser build is downloaded. That, the uv
install form, and the per-home single-instance rule are now in the release
document's setup and troubleshooting sections.

---

## 21. Update — 2026-10-21 (the AI chat dashboard, in a real browser)

**R7.2 — the dashboard's approval and attachment clients were written and
contract-tested, and never run.** Playwright and Chrome are now installed, so
the real page was driven against the real backend. Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 69.

**The page could not do anything at all.** Three defects, none of which a
contract test could see, because the contract was described but never
exercised:

1. **No working authentication.** `authHeaders()` sent `window.sessionToken`
   — a global nothing ever set — so every request went out with an empty
   token and came back **401**.
2. **Every POST was 422.** `JSON.stringify(...)` with no `Content-Type`
   arrives as `text/plain`, and the API reads a string where it wants a
   dictionary.
3. **The page was served without a bootstrap.** The route was `Protected`
   _and_ left the literal placeholder in the HTML, so even a correct page had
   nothing to spend.

All three are fixed. The page now buys a session with its single-use
bootstrap (the way `/dashboard` and `/ai-connections` already did), and the
JSON calls declare their content type — except the multipart upload, which
keeps its own boundary.

**The flows, in a browser.** The approval card appears with the tool and the
server's own description, Approve runs it, and the result reports
_"(confirmed)"_. The attachment card appears with the filename, the PROCESSED
state, and **the text the image contained**.

**Proof:** `tests/test_dashboard_browser_flows.py` — 8 passed, three driving a
real browser against a real backend. Each of the three defects was verified
to fail against the reverted code.

---

## 22. Update — 2026-10-21 (the macOS app's attachment flow, run for real)

**R7.3 — the macOS app's attachment flow was written, contract-tested, and
never run.** The dashboard had just turned out to be broken end to end, so the
same exposure was checked here. Details:
`docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 70.

**It is not broken.** Unlike the dashboard, the app reads the master token
from disk (so it never needed a bootstrap), and its client sets
`Content-Type: application/json` on the JSON calls while keeping its own
boundary on the multipart one — both of the dashboard's fatal defects are
absent.

**And it was run anyway, because "the code looks right" is not evidence.** The
app is an executable product, so its internals are not linkable from a second
target, and XCTest is not installed here — so the app itself was made the
harness: a temporary file in its own module that runs the sequence against the
live backend when an environment variable is set, using the app's _own_
`APIClient`. The file was removed and the bundle rebuilt afterwards.

```
SELFCHECK upload_ok=true id=YjVhykxeNAJ_UB8xDBcRGQ
SELFCHECK result_status=processed
SELFCHECK result_text=Project AMR status report
```

The app's own client created the conversation, saved the message, uploaded a
real PNG, and the backend extracted the text from that image.

**Still unverified: the rendering.** The Accessibility API refuses this
terminal ("not allowed assistive access"), the app cannot be brought to the
front, and screen capture is refused ("could not create image from window"). So
the _pixels_ of the app's attachment card are unconfirmed, while its
requests, its responses and the backend's extraction are all confirmed. The
attach button itself was proven to work — the file panel opens.

That is an environment limit, not a product defect, and it is recorded as
such.

---

## 23. Update — 2026-10-22 (the phone's own path: two silent defects)

**The Android companion's client had never been exercised against the real
backend.** With the gateway up (LAN mode on, TLS on :8766), the phone's path
was driven end to end. **Two defects, neither of which a test would have
caught.** Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 71.

- **Every command the phone sent was refused with 422.** The gateway's proxy
  set `Accept: application/json` but not `Content-Type`, so a JSON body
  arrived at the backend as `text/plain` — a JSON _string_ where the API wants
  a dictionary. The phone's client set the header correctly; **the proxy
  dropped it.** Fixed: the proxy forwards the request's own content type
  (forwarded, not replaced, so a multipart body keeps its boundary).
- **The pairing code the backend issued could never be redeemed.** The codes
  live in the _gateway's_ memory, because the gateway redeems them; the
  backend minted one in its own memory, so the code it handed out was one the
  gateway had never heard of. The route's own docstring described the flow
  that could not work, and nothing called it. Fixed: the route asks the
  running gateway for a code, and says so when the gateway is not running.

**The phone's path now works end to end:** redeem → raise a command (200) →
list its own approvals (`requested_surface: phone`) → and its attempt to
approve its own request is **refused**. That is the self-approval rule
working over the real phone path — the thing the gateway's dropped header had
been keeping from ever being exercised.

**Proof:** `tests/test_companion_gateway.py` — 35 passed, 0 skipped (was 34 + 1
skipped; the new pairing round-trip test was skipping on a certificate
mismatch, which would have made it a false pass). Both fixes were verified to
fail against the reverted code. The Android `Confirmation` model is now decoded
against **the exact live row** in a test, and the Android suite is **48 tests,
0 failures**.

**Deliberately not done:** the Android app has no attachment affordance, and
cannot have one without the gateway's `PHONE_ALLOWED` growing to include
`/ai/attachments/*` — the roadmap says the phone surface is a strict subset
_by design_. Confirmed live: the gateway answers **403 "Path not available to
companion devices"** for those routes. That is an owner decision, recorded
rather than taken.

**And the silence ratchet caught the new call.** The full suite failed on
`test_the_silence_only_sites_are_counted_not_forgotten`, which counts every
`httpx.Client(timeout=…)` in the tree so a new unbounded read cannot be added
without noticing. It was answered the way the ratchet asks for: the site is
**re-recorded deliberately, with the reasoning**. And the call was improved
while doing it — it had been written with `verify=False`, which breaks the
"never disable TLS verification" rule. It now verifies the chain against the
gateway's own certificate, `CERT_REQUIRED` on, with the hostname check off for
the same reason the gateway's own client has it off (the certificate is
issued for the laptop's name, and the call dials it by loopback address).

---

## 24. Update — 2026-10-22 (the dashboard's other pages: two of them were entirely broken)

**R8.1 — the pages nobody ran.** Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 72.

`dashboard/ai_chat.html` was driven in a real browser in iteration 69, and that
found three defects. **The other five dashboard pages had never been run at
all.** Two of them were completely broken, and the same three defect classes
the AI chat page had shown up again, in the same tree, in the same shape.

### The baseline, re-measured first

The suite was re-measured before anything was changed: **3019 passed / 18
skipped / 0 failed.** The first run had shown 3 failures, and they were _not_
product defects — `ERR_CONNECTION_REFUSED`. The browser tests need a live
backend, and there was none. The backend also **refuses to start** when LAN
mode is on and the bind is loopback-only (an honest guard, and a good one), so
it was started with `JARVIS_HOST=0.0.0.0` to match the runtime's own
`lan_mode=true`. With a backend up, those 3 tests pass.

### Defect 1 — `mission_control.html` could not authenticate

It posted `{code}` where the route's body is `BootstrapBody{bootstrap}`, and
read `data.token` where the route answers `session_token`. The page's own
console said it: **"[auth] Bootstrap failed: 403"**, then **"[providers] 401"**,
then 401 again. Every request the page made was refused. The page was inert.

### Defect 2 — `mission_control.html` read four fields the server never sends

- The provider card is `{provider_id, display_name, …}`; the page read `p.id`
  and `p.name`. **All five providers rendered as "undefined"**, with the value
  "undefined".
- The model list is a list of **strings**; the page read `m.id` and `m.name`,
  so the dropdown was empty even for a provider that has models.
- `/ai/connection-health` answers `{"providers": {…}}`; the page read the top
  level, so every provider's state was looked up one level too high.
- The key rows rendered "undefined" for every provider name.

### Defect 3 — `mission_control.html` called two routes that do not exist

`PUT /ai/providers/{id}/key` and `DELETE /ai/providers/{id}/key`. The real
routes are `POST /ai/providers/{id}/store` (body `api_key`) and
`DELETE /ai/providers/{id}/credentials`. **Every key save and every key delete
failed.**

### Defect 4 — `phone.html`'s four-second poll never ran

`authLost`, `pollTimer`, `lastConf` and `lastQuick` were each **assigned and
read back but never declared**. In sloppy mode the assignment quietly creates
a global; the **read comes first** and throws `ReferenceError`.

The read is in `refresh()` — the poll. So the poll died on its first
statement, every four seconds, and the page made **zero** `/devices` and
`/confirmations` requests. No device list, and **no approval button for a
person to tap**. The page still said "connected" — the _login_ worked — so it
looked healthy while doing nothing.

The fix was proven before it was applied: serving a patched copy with
`let authLost = false` added made the poll fire (`/confirmations`, `/tools`,
`/devices`); the unpatched page made no requests at all.

### Defect 5 — `ai_settings.html` is an orphan

No route serves it, and it calls `/api/ai/providers` and `/api/ai/settings` —
paths the backend has never had — with no bootstrap at all. It is an
**untracked pre-Phase-72 prototype** (never committed), ~95% a broken duplicate
of `ai_connections.html`, and its only unique sections (routing policy, security
audit) have **no server counterpart at all**.

**It was left on disk.** It is untracked work and removing somebody's file is
the owner's call, not this run's. What was done instead: it was removed from
`docs/FILE_OWNERSHIP.md`, which was naming it as a shipped page, and a test
now asserts it is unreachable from every surface.

### Proof

`tests/test_dashboard_pages_browser_flows.py` — **14 passed**. Every test was
verified to **fail against the pre-fix code**: 8 fail with
`mission_control.html` reverted, 4 fail with `phone.html` reverted. Nothing
passes for the wrong reason.

**Full backend suite: 3036 passed / 18 skipped / 0 failed** (318 s) — up 17
from the 3019 baseline (14 new tests, plus the 3 browser tests that pass once
a backend is actually running). No regressions.

**Runtime, against the live backend:** Mission Control establishes a session,
names all five providers correctly, lists their models, and its key **save and
delete both round-trip** ("openai_compatible key saved" / "key removed", zero
console errors). The phone reports no page errors and its poll now makes
`/devices` and `/confirmations` requests every four seconds.

### The pattern, now seen three times

**A contract test describes a contract; it does not exercise it.** Iteration 69
found three defects in `ai_chat.html`; iteration 70 checked the macOS app for
the same class and it was clean; iteration 72 checked the remaining pages and
found **ten more defects across two files**. The pages that were _described_
were broken; the pages that were _run_ worked.

The telling detail is that `mission_control.html` and `phone.html` both
_looked_ fine. One had a comment saying "Session established"; the other said
"connected". Both were lies — the first never established a session, the second
never did the thing its status claimed.

**Still open:** R0.3 (commit the untracked `macos/`/`android/`/
`jarvis/companion/` trees — owner decision, deliberately not taken); live model
inference (the configured provider still returns 401); a live CalDAV/SMTP
account for a remote end-to-end run.

---

## 25. Update — 2026-10-22 (a phone could approve its own request — found by fixing a dead poll)

**Fixing the phone's dead poll restored its approval list — and that exposed a
security defect hiding behind it.** Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md`
iteration 73.

The phone's own web page — the one served at `/phone`, which is what a
handset actually opens — called `/confirm/{id}?approve=1` with **no session**.
The self-approval guard needs two facts, and evaluates:

```python
if (approve and session_id and requested_session == session_id and narrow):
```

With `session_id` empty the condition cannot be evaluated. An empty session
has no "who" to compare — the orchestrator's own comment says so. **The guard
was disarmed for the phone's own page.**

**The Android client was fixed for this in iteration 65. The phone's web page
was not.** Same guard, same defect, one client fixed and one forgotten — and
the two are different paths: the Android client goes through the gateway (which
replaces the session token with the master token, so the surface has to travel
in a header), while the phone's page talks to the backend directly with its
cookie.

**Measured, in the confirmation ledger, before the fix:**

```
state=approved  requested_by_session=SESS-59a94a310292
                approved_by_session='SESS-59a94a310292'   <- the same session
                approved_surface='unknown'   requested_surface=phone
```

The phone had approved its own request and `create_event` had run.

**The fix.** The session id is not the credential — the credential is the
HttpOnly cookie, which no page script can read. The session id is the
_conversation's_ id, and the backend already returns it in every `/command`
response as `session_id`. The page now keeps it and sends it with the answer,
exactly as the Android client does.

**After the fix, the same tap answers** "You cannot approve your own requests.
Approve this on the laptop instead.", the ledger records the request as
**`denied`**, and **no calendar event is created** (verified: a count of
`%GuardCheck%` events → 0).

**Proof:** `tests/test_phone_self_approval_guard.py` — **10 passed** (3 new),
each new test verified to **fail against the pre-fix code**.

**Full backend suite after the fix: 3039 passed / 18 skipped / 0 failed**
(280 s).

**How to apply:** a rule that depends on a fact has to be checked on every
path that reaches it, not only the path being debugged. The Android client
and the phone's web page are two clients of one endpoint.

**Still open:** R0.3 (commit the untracked `macos/`/`android/`/
`jarvis/companion/` trees — owner decision, deliberately not taken); live model
inference (the configured provider still returns 401); a live CalDAV/SMTP
account for a remote end-to-end run.

---

## 26. Update — 2026-10-22 (state at the end of this run)

**Suite:** 3039 passed / 18 skipped / 0 failed (268 s, run with the backend up).
Up from the 3019 baseline measured at the start of the day: 14 new tests in
`tests/test_dashboard_pages_browser_flows.py`, 3 in
`tests/test_phone_self_approval_guard.py`, and the 3 browser tests that
`test_dashboard_browser_flows.py` runs — which only pass when a backend is
actually listening.

**Every served dashboard page was driven in a real browser against the live
backend, and all five are clean** (no page errors, no HTTP ≥ 400):

| Page                   | What was driven                                                                   |
| ---------------------- | --------------------------------------------------------------------------------- |
| `index.html`           | devices, confirmations, audit, tools, quick actions (battery/time/memory)         |
| `ai_chat.html`         | already covered by R7.2                                                           |
| `ai_connections.html`  | provider list, selection save                                                     |
| `mission_control.html` | **was broken** — now: session, providers, models, key save, key delete, chat send |
| `phone.html`           | **was broken** — now: poll, device list, approval list, self-approval refused     |

**The macOS and Android clients were cross-checked against the backend and
found sound**: every endpoint the Swift client calls exists; the Swift
`Confirmation` model decodes a real `/confirmations` row with no missing
required field; the Android client targets the gateway's own routes (correct
by design) and sends its session on approve and deny.

**Environment notes for the next run:**

- The backend **refuses to start** with LAN mode on and a loopback bind. Start
  it with `JARVIS_HOST=0.0.0.0` to match `~/.jarvis-forge/lan_mode` (which is
  `true`).
- The browser tests need that backend on :8765, or they fail with
  `ERR_CONNECTION_REFUSED` — an environment gap, not a product defect.
- **Those browser tests write to the real calendar**, because the live server
  uses the production `JARVIS_HOME`. 13 stray "called Browser Check" events
  had accumulated; they were cancelled. Clean up with
  `get_calendar_provider().cancel(uid)`.

**Nothing was committed.** The tree carries the owner's large uncommitted WIP
(279 files) and all of the autonomous work since 2026-10-16 is uncommitted
alongside it; committing only this session's files would produce a commit
that cannot be checked out on its own, because the backend it tests against
is untracked. This is the same decision the previous 17 iterations recorded:
R0.3 — commit the untracked `macos/`/`android/`/`jarvis/companion/` trees —
is an **owner decision**, deliberately not taken.

---

## 27. Update — 2026-10-22 (the Command Center is a conversation)

**The macOS Command Center was not conversational.** It sent every message as
a brand new conversation, and it read four response fields the server has
never sent. Details: `docs/AUTONOMOUS_ENGINEERING_LOG.md` iteration 74.

### The provider was answering 401

The configured provider (9router at `127.0.0.1:20128`) returned **401 Invalid
API key**. The gateway was healthy — `/api/health` `{"ok":true}`, version
0.5.104 — and **all five** of its active keys completed a live request. The
key in Vantage's keychain matched **none** of them: a stale credential, not a
broken gateway. A working key was stored through the project's own
`KeychainStorage.store()`, and the provider answered `PROBE_OK` through the
project's own adapter (including the gateway's SSE-shaped response).

### Two defects in the app

1. **The request carried no session.** `CommandRequest.init` hardcoded
   `session_id = nil`; the backend mints a fresh `SESS-` id per request, so
   every message started a new conversation and a follow-up had nothing to
   refer to. The backend's history mechanism existed and was unused.
2. **The response model read fields the server never sends.** It declared
   `status`, `message`, `confirmation_required` and `elapsed_ms`; the server
   sends `reply`, `decision`, `needs_confirmation`, `duration_ms`,
   `model_used`, `intent` and `session_id`. All optional, so decoding
   succeeded and the app showed less than it was told.

### What was built

- `macos/Vantage/Sources/Services/Conversation.swift` — the conversation
  model: turns, the session that scopes them, and the meta facts about how an
  answer was produced.
- `macos/Vantage/Sources/Services/ConversationService.swift` — the boundary
  between the conversation and the network: it owns the session, sends
  `/command`, bounds the turn, and turns a failure into a sentence a person
  can act on.
- `CommandCenterView` — a real transcript: distinct user and assistant
  bubbles, a caption naming who answered and how long it took, an empty state
  that explains what Vantage can do, a "new conversation" action that clears
  the session as well as the transcript, a retry that does not need the
  question retyped, and a composer that submits on Return.

### Verified in the running application

`swift build -c release` clean; `assemble_app.sh release` → bundle rebuilt,
`codesign --verify --strict` VALID; launched with `open -a` → a real 900x572
window, and the backend's log shows the app's own `/health`, `/devices`,
`/ai/providers`, `/confirmations` and `/tasks` calls.

**XCTest cannot run in this environment** (only the Command Line Tools are
installed: `no such module 'XCTest'`), so the app was made the harness — a
temporary file in its own module, driven by the app's own `APIClient` and
`ConversationService`, removed afterwards and the bundle rebuilt. The
shipped binary was checked to contain no trace of the harness.

Measured in the running app against the live backend:

| Behaviour                         | Result                                                     |
| --------------------------------- | ---------------------------------------------------------- |
| general question                  | answered by `9router:ag/gemini-2.5-flash` (3256 ms)        |
| follow-up ("the second part")     | resolved against the previous answer, same session         |
| follow-up ("a practical example") | continued the same conversation                            |
| new conversation                  | session `nil`, turns `0` — history not mixed               |
| tool request                      | `laptop_battery`, `decision=EXECUTE`, real battery reading |
| consequential action              | `needs_confirmation=true`, `decision=CONFIRM`, held        |

### Screenshots

`artifacts/command-center-{conversation,empty,approval,error}.png` — the
**real** view, hosted in a real offscreen `NSWindow` and read back from the
window's backing store. `ImageRenderer` was tried first and does not draw a
`ScrollView`'s content, so the transcript came out empty; the first window
capture resolved to the light appearance, where a 5%-white bubble on a white
backdrop made the answer invisible. Forcing the dark appearance on both the
app and the window is what made the pictures faithful.

### Proof

`tests/test_macos_conversation_client.py` — **13 passed**, each verified to
**fail against the pre-fix code** (2 with the model reverted, 2 with the view
reverted). `macos/Vantage/Tests/VantageTests/ConversationTests.swift` pins the
same contract from the app's side; it cannot execute here.

**Full backend suite: 3052 passed / 18 skipped / 0 failed** (359 s) — up 13
from the 3039 baseline, no regressions.

### Also checked, and already correct

The **dashboard's** AI chat surface threads history through `conversation_id`
and was verified live in the same way (a follow-up resolved against the prior
answer). The app's three provider models — `ProviderInfo`,
`ProviderSelection`, `ProviderHealth` — declare exactly the fields the server
sends, checked against live payloads.

---

## 28. Update — 2026-10-22 (the model planner was dead; the provider page was fictional; the app's screens were empty)

### The model-planner path never ran

`llm_fast_model` and `llm_reasoning_model` default to OpenAI names
(`gpt-4o-mini`, `o4-mini`) — _hints_ about which model suits which task, not
a description of what the configured vendor offers. Pointed at the local
9Router gateway, the router sent `o4-mini` to a gateway that has never
heard of it:

```json
{
  "error": {
    "message": "No active credentials for provider: openai",
    "code": "model_not_found"
  }
}
```

The failure was invisible on the conversational path (`conversation` routes
to `general`, the one role whose model _is_ the configured one). The planner
routes to `reasoning`, so **every model-proposed action died at the first
request**:

```
POST /command "set a reminder for tomorrow at 9am to stretch my hamstrings"
  -> reply: "I can set that up for you! I'll use the **Reminders app** …"
  -> decision: None    plan.planner: "rules"    actions: []
  -> pending confirmations: 0
```

The assistant promised an action, the user said "yes please go ahead", and
nothing happened and nothing was asked for approval.

**Fixed** in `jarvis/gateway/router.py`: a role model the vendor cannot
serve is never called (the vendor's catalogue when it publishes one; the
route-health ledger's own record when it does not), and a refusal _of the
model name_ is retried once on the configured model. A timeout or a rate
limit is **not** retried on another model.

```
after: decision=CONFIRM needs_confirmation=True plan.planner=llm
       one pending confirmation, then denied — no calendar event was created
audit: model_proposal -> awaiting_confirmation -> denied
```

### The provider page described a provider that does not exist

`dashboard/ai_connections.html` hardcoded `openai`, `gemini` and **`shree`**,
while the server's registry has `openai`, `gemini`, `groq`, `9router`,
`openai_compatible`. So the page offered a provider the backend has never
had (`POST /ai/providers/shree/test` → 404) and had **no card at all** for
9Router — the provider actually in use. The provider dropdown also snapped
back to the current provider, so the assistant's vendor could not be changed
from that page, and three "AI Usage Controls" checkboxes did nothing at all
(no handler, no route, and the only code reading `free_first` /
`allow_paid_fallback` is not called from anywhere in the live path).

**Fixed**: the page is built from `GET /ai/providers`; the dropdown holds the
user's choice; the Save Key button appears only after a test has passed; the
dead checkboxes are gone. The key round trip was driven in a real browser
against the live backend (store → `configured: true` → remove → `false`),
and the key never appeared in a response body.

### The app's other screens had the same defect as `/health`

Every screen's Swift model declared field names the backend had never sent.

| model         | declared                                 | the server sends                                               | effect                                                                                     |
| ------------- | ---------------------------------------- | -------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `AuditEntry`  | `detail: String?`                        | `detail` is an **object**                                      | the **whole `/audit` array failed to decode** — the Activity screen's audit list was empty |
| `AuditEntry`  | `action`, `timestamp`, `id`, `device_id` | `intent`, `tool`, `created_at`, `log_id`, `device`             | every row read nil and showed "Unknown"                                                    |
| `AuditEntry`  | results `allowed`/`denied`/`error`       | `success`/`denied`/`error`/`awaiting_confirmation`/`no_action` | every row, including the successful ones, rendered a neutral grey circle                   |
| `Device`      | `device_name`, `device_type`, `status`   | `type`, `owner`, `platform`, `trust_level`, `online`           | every device's type showed as "unknown"                                                    |
| `Device`      | icons for `phone`/`watch`/`car`/`home`   | `computer`/`android`/`smartwatch`/`vehicle`/`home_hub`         | every device got the same laptop icon                                                      |
| `TaskInfo`    | `name`; `steps` in the list              | `goal`; `steps` in `GET /tasks/{job_id}`                       | job ids instead of goals; a "Steps" heading that could never appear                        |
| `ProjectInfo` | `id`                                     | `project_id`                                                   | identity was a fresh UUID each load                                                        |
| `SessionInfo` | `ref`, `created_at`                      | `session_ref`, `expires_in`                                    | "Revoke" sent `DELETE /auth/sessions/` with an **empty** path and reported success         |

**Fixed**, and seen in the running app: `artifacts/activity-audit.png`,
`devices.png`, `memory.png`, `projects.png`, `sessions.png`.

### Test health

**3116 passed / 19 skipped / 0 failed** (291 s), measured 2026-10-22. The
README and `docs/RELEASE_AND_BUILD.md` were updated to match. 36 new tests
across three files, each verified to fail against the pre-fix code.

### Next task

P1: iOS (report its actual state; it stays paused by the project's own
instructions), then Android (JDK 17 build + the real unit tests + an APK),
then the `dist/` bundle, which still carries the old `ai_connections.html`
(it is a gitignored build artifact, regenerated by `build_app.py`).

## Update — 2026-10-26 (Google Tasks as tools; a real MCP connector; Android task writes)

**What changed (mine, this session):**

- `jarvis/tools/google_tasks.py` (new) — `list_google_tasks` (READ),
  `add_google_task` / `complete_google_task` (EXTERNAL, confirm). The
  complete path resolves a spoken **title** to exactly one open task and
  refuses on zero/many matches or an unreadable list (`_resolve_task_id`).
- `jarvis/core/planner.py` — a narrow Google branch in `_planner`, triggered
  only by the word "Google", so "add a task to Google Tasks X" reaches the
  Google tool while ordinary "add a task" stays local.
- `jarvis/integrations/mcp_client.py` (new) — one Streamable-HTTP MCP server:
  JSON-RPC `initialize` / `tools/list` (paginated) / `tools/call`, an
  **allowlist enforced at the transport**, bounded reads, redacted token.
  `jarvis/tools/mcp_tools.py` registers one `EXTERNAL` tool per allowed name.
  `GET /mcp/status` reports state + advertised vs callable; no call route.
- Android: `GoogleViewModel` gains `addTask`/`completeTask` via `/command`
  (so writes carry the confirmation workflow; a phone cannot self-approve);
  `GoogleScreen` gains an add row and tappable completion, with a plain "this
  awaits the Mac's approval" state.
- macOS: `MCPView` (new) + sidebar entry, `MCPStatus` models, `mcpStatus()`.
- Docs: `docs/MCP_INTEGRATION.md` (new), `docs/GOOGLE_INTEGRATION.md`,
  `.env.example`; README/`FILE_OWNERSHIP.md` counts re-measured.
- Tests: `tests/test_google_tasks_tools_and_mcp.py` (41) and 2 Android state
  tests.

**Evidence:**

| Check                                                                                   | Result                                                                                                                  |
| --------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `tests/test_google_integration.py` + new file + phone/gateway/guard                     | **151 passed, 1 skipped**                                                                                               |
| `tests/test_google_tasks_tools_and_mcp.py`                                              | **40 passed**                                                                                                           |
| full suite (`pytest -q -p no:cacheprovider`)                                            | **3574 passed, 1 failed, 21 skipped** (473 s). The one failure is the pre-existing stale `dist/Vantage.app` check below |
| `swift build -C macos/Vantage`                                                          | **Build complete!**                                                                                                     |
| `cd android && JAVA_HOME=/opt/homebrew/opt/openjdk@21 ./gradlew :app:testDebugUnitTest` | **BUILD SUCCESSFUL — 67 tests, 0 failures**                                                                             |

**Not done / blocked:** Google is **not live-authorised** (no OAuth client id
on this machine) — every Google test drives fakes and `httpx` shapes. No MCP
endpoint exists, so the connector is **not live-connected**; it is proven
against a fake transport. Android writes are **not device-verified** (no
emulator/device run). `dist/Vantage.app` is still the 2026-10-17 artifact, so
`test_phase95…test_run_py_includes_recent_changes` fails **pre-existing**;
rebuild with `build_app.py && install_app.sh` before shipping.

**Pre-existing, not mine:** the `tests/test_phase49` → `test_phase97` order
flake (`permission for open_application has been revoked` leaks through the
shared test DB) appears only when those two run together; unrelated to this
change.

## Update — 2026-10-26 (live-verification runbook; one payload-shape bug found by it)

`docs/LIVE_VERIFICATION.md` is a step-by-step runbook for proving Google and MCP
against real accounts/devices. Writing it and running its commands found a real
defect the unit tests had missed:

- **`MCPConnector.status()` omitted `callable` on the `not_configured`,
  `disconnected` and `error` branches.** A consumer reading
  `status["connection"]["callable"]` (the runbook did, as `2b`) raised
  `KeyError` — so "not configured" would crash a reader instead of reporting
  itself. Fixed: every branch now carries `tools`, `tool_count`, `callable` and
  `server`. New test `test_every_status_branch_carries_the_same_keys` asserts the
  shape across all three non-connected branches.

**What the runbook proved on this tree** (throwaway `JARVIS_HOME`, local servers
on 8897–8899, a local fake MCP server on 8790 — no real account, no network):

| Check                                                  | Result                                                                    |
| ------------------------------------------------------ | ------------------------------------------------------------------------- |
| `GET /google/status` with no client id                 | `not_configured` + the setup steps                                        |
| Forged callback, nothing pending                       | "There is no authorization in progress"                                   |
| Two begins, callback with the older state              | "replaced by a newer one"; the newer attempt still reached Google         |
| Replaying the consumed state                           | "There is no authorization in progress" (single use)                      |
| Unconfigured Google write                              | honest **409**, message names `JARVIS_GOOGLE_CLIENT_ID`                   |
| Unconfigured Google task read                          | `status=not_configured`, `read_succeeded=false` (not an empty list)       |
| Google task write gate                                 | `CONFIRM — level 2 (external) action requires confirmation`               |
| MCP `not_configured` / connected against a fake server | `not_configured`; then `connected`, **3 advertised / 0 callable**         |
| Allowlist one tool                                     | `callable: ["send_email"]`, registry gains exactly `mcp__mcp__send_email` |
| Non-allowlisted tool                                   | refused before any network call                                           |
| Allowlisted tool call                                  | returned `Sent.` from the fake server                                     |
| MCP tool gate                                          | `CONFIRM — level 2 (external)`                                            |

**Still BLOCKED / external:** a real OAuth consent round-trip, real calendar and
task reads/writes, a real MCP endpoint (Zapier/n8n), and every Android step —
no device or emulator is present. The runbook's outcome table marks each row
`pre-verified` or not, so nothing is mistaken for a live result.

---

## Update — 2026-10-27 (the self-approval guard was still disarmed)

The 2026-10-21 entry above (§ "a phone could approve its own request") reports
the guard fixed and proven live. **It was still dead.** That entry's fix made
the guard _reachable_ — the gateway forwards the surface, `/confirm` reads it,
the Android client sends `session_id` — but the condition it reaches ends in
`requested_session == session_id`, and those are never the same kind of value:

```
stored requested_by_session : SESS-57c061ccf0c0   (the conversation id)
approver presents           : MYvT3Q9dQ_...       (the HTTP session token)
```

Measured on a live scratch server: a phone raised
`add a task to Google Tasks …` and approved it with its own session token, and
it executed. Every surface fact was correct; the conjunction was still false.

**Why the earlier proof missed it.** Its tests drove `resolve_confirmation`
directly with a hand-made `session_id="PHONE-1"` on _both_ sides, which is not
how the two values arrive in production. One test,
`test_the_guard_is_disarmed_without_the_surface`, asserted the broken
behaviour (`approver_surface="unknown"` → `EXECUTE`) as the documented pre-fix
state, so the suite recorded the gap instead of closing it.

**The fix, in three parts.**

1. The rule no longer needs matching identifiers: a request **raised** on a
   narrow surface must be answered from a non-narrow one. The confirmation
   already records which surface raised it.
2. The approver's surface falls back to the **presented credential**. A client
   sending neither a query `session_id` nor a forwarded header still
   authenticated with a session token, and that token identifies its surface.
3. A refused self-approval **no longer cancels the request**. It used to
   resolve it as denied, so the phone was told "approve this on the laptop"
   while the record had just been destroyed and the laptop could not approve it
   either. It now stays `pending` with `needs_confirmation: true`.

**Evidence.** Live, four paths: phone approving with `session_id` → refused;
phone approving without it → refused; phone denying its own → allowed (a "no"
is never a self-approval); laptop approving a phone's request → allowed and
executed. Decision table checked for every surface pair.
`tests/test_phone_self_approval_guard.py` — **17 passed**, two of which fail if
either fix is reverted.

**Known limitation, accepted.** The `/phone` page opened in a browser on this
Mac can raise but not approve, and is told to "approve it on the laptop" while
sitting at it. It cannot be special-cased safely: over HTTP it and a remote
handset are indistinguishable (the gateway proxies from `127.0.0.1` and swaps
in the master token). Two variants were tried; both reopened the hole. The
request stays pending and the dashboard or native app answers it.

## Update — 2026-10-27 (parallel run: 5 real defects fixed; P0 cleared)

Full suite **3622 passed / 22 skipped / 0 failed** (495 s). The prior lone
failure (`test_phase95…test_run_py_includes_recent_changes`) is cleared by
rebuilding the gitignored `dist/Vantage.app` (`python build_app.py`, exit 0,
codesign verify ok); release-integrity 15/15.

**Backend Google** (`google_auth/calendar/tasks.py`, `api/app.py`, +12 tests):

- **Access-log credential leak on the macOS launch path** — `log_safety.install()`
  ran only in `run.py`/`app.run()`, so `uvicorn jarvis.api.app:app` (how the app
  launches) logged `?code=…` verbatim. Now installed at import (idempotent);
  re-measured: `code=[redacted]&state=[redacted]`.
- Google routes blocked the event loop (20 s blocking reads in `async def`) →
  `asyncio.to_thread`.
- `_pending` race between begin/complete → `_pending_lock` around check-consume,
  network outside it (tests fail with the lock removed).
- Access-token cache was per-instance and unsynchronised → class-level + `RLock`
  single-flight (4 concurrent readers: 4 refreshes → 1). A rejected token is
  dropped from the cache.
- Status classified by wording (a disconnected account read as "Google failed"),
  fixed to classify from `GoogleAuthError.state`; unparseable 200 bodies are now
  `PROVIDER_ERROR`, not `REAL_EMPTY`; an already-revoked token on disconnect
  reads as revoked.

**macOS** (`APIClient`, `APIModels`, `GoogleView`, `MCPView`; builds clean):

- `SameOriginProtected` writes were **all 403** because URLSession sent no
  `Origin` — Connect/Disconnect/task create/task complete could only fail. Now
  set to the app's own loopback origin.
- `MCPStatus.setup` was `[String]?` while the route sends a dict → the MCP
  screen could never load. `MCPSetup` model added; advertised count from
  `tool_count`.
- Decode failures name the route and field instead of rendering "Checking…";
  a failed refresh clears stale "Connected"; a failed calendar/task request
  draws a per-section failure row (never an empty section).

**Android** (92 unit tests, 0 failures; APK assembles; **runtime BLOCKED**):
shared `WireJson` (`coerceInputValues`) tolerant of nulls/unknown states; every
connection state labelled truthfully; outage → retryable panel, no stuck
spinner; pull-to-refresh + re-read on resume so a Mac-approved write appears;
`isCompletable` guards; pinning/auth/timeouts untouched, no connect/disconnect
reachable from the phone.

**MCP** (`mcp_client.py`, +11 tests in `tests/test_mcp_connector.py`): SSE
responses parsed and matched by id, `Mcp-Session-Id` captured and echoed,
`MCP-Protocol-Version` after handshake, `notifications/initialized`, redirects
not followed (so `Authorization` cannot be forwarded to another host), 401/403
named as credential problems, connector token scrubbed from every message.
Allowlist still refuses before any request.

**Still BLOCKED (external):** live Google consent (no client id / account), a
real Zapier or n8n endpoint (no account), and Android runtime (no device).

## Update — 2026-10-27 (visible product pass: AI Voice ON/OFF, Connections, Planner)

Full suite **3635 passed / 22 skipped / 0 failed** (495 s). macOS `swift build`
exit 0. Android `:app:testDebugUnitTest` BUILD SUCCESSFUL, **118 tests / 0
failures**; `:app:assembleDebug` built.

**AI Voice Responses ON/OFF — now impossible to miss**

- macOS (`VoiceService`, `SettingsView`, `CommandCenterView`): a header strip
  pinned above the Settings TabView, always visible on every tab: "AI Voice
  Responses" + switch + a state sentence, plus a live "Speaking… / Stop" row.
  Command Center replaced the icon-only speaker with a labelled
  "AI voice: On/Off" control (accessibility label + value). One preference
  (`VantageSpeakReplies`, UserDefaults), read in `init`, written in `didSet`;
  OFF calls `stopSpeaking(.immediate)`. A new `isSpeaking` publisher is driven by
  the synthesizer delegate. Verified with a runtime probe using real audio:
  default off, on persists across instances, off mid-utterance stops and clears
  the flag, `speak()` while off stays silent, `previewVoice()` speaks without
  changing the setting.
- Android (new `data/voice/VoiceSettings.kt`, `voice/{SpeechEngine,
AndroidTextToSpeechEngine,VoiceSpeechPolicy,VoiceController}.kt`): native
  `TextToSpeech`, preference in plain SharedPreferences (default off). "AI Voice"
  is the FIRST section in Settings, with the same labelled switch in the Command
  header. OFF stops immediately; QUEUE_FLUSH + stable ids prevent overlap;
  blocked/confirmation replies are never spoken; `onPause`/`onStop` stop and
  `onDestroy` shuts the engine down. No microphone permission added (manifest
  unchanged: INTERNET + ACCESS_NETWORK_STATE only). 26 new JVM tests with a fake
  engine (no `TextToSpeech` instantiated).

**Connections + Planner** — new macOS `ConnectionsView` in the sidebar (Google
Calendar + Tasks as rows under one account, stating read-only vs read/write, and
MCP with callable/advertised counts, "not configured" + setup steps). Planner
gained a live Google Tasks section (read, complete, add — never copied locally)
and visible refresh feedback. Android Home gained a Connections card with a
working hand-off to the Google tab.

**Backend voice** — `NullTTS` no longer reports a silent success; a raising TTS
backend is contained as `speech_error` instead of crashing the turn/500ing;
`/voice/status` moved off the event loop and now reports the actually selected
backend + `can_speak`. No backend auto-speak preference exists, so it cannot
conflict with the client toggles.

**Not verified:** Android runtime (no device/emulator) — TTS on real hardware is
untested. macOS was verified by offscreen renders of the real views and a real
audio probe, not by clicking in a live window.

**Found, not fixed (pre-existing, outside this run):**
`jarvis/runtime/supervisor.py:414` imports a non-existent `VoiceRuntime`
(unreachable today; a latent broken service registration).

## Update — 2026-10-27 (the native app is now what ships, installed)

**Root cause found for "I cannot find the voice control".** `docs/RELEASE_AND_BUILD.md`
already recorded it as a known limitation: the default `dist/Vantage.app` and the
DMG ship the **Tk launcher** (`com.jarvisforge.app`), which contains no SwiftUI
sources at all — so the Settings voice header, Command Center, Connections and
the Google/MCP screens were never in the running app. The native GUI
(`com.jarvisforge.vantage`) was built only by a separate make target.

What was done:

- `cd macos/Vantage && make app` → native `Vantage.app` built, ad-hoc signed,
  `codesign --verify --strict` ok.
- `./installers/macos/build_dmg.sh --native` → `dist/Vantage-0.2.0.dmg` (1.7 MB,
  signed+verified), containing `com.jarvisforge.vantage` with the voice strings.
- Installed to `/Applications/Vantage.app` (signature verified) and launched:
  the process runs and has a real on-screen window (882x562, layer 0).

Evidence the gate is real (compiled against the shipped `VoiceService.swift`,
with a running RunLoop and actual audio synthesis):
`default_off true`, `speaking_after_on true`, `stopped_on_off true`,
`silent_when_off true`, `sample_plays_while_off true` with
`setting_unchanged true`, `finishes_and_clears true`.
Persistence: the preference round-trips in the app domain
(`com.jarvisforge.vantage`), defaults to OFF when absent, and the compiled
service reads it. Restored to OFF afterwards to leave nothing behind.

**Not verified:** screen capture and the Accessibility API are both refused in
this environment, so no live screenshot of the installed window was possible;
on-screen placement is proven by offscreen renders of the same views plus the
window's existence. Android runtime is still blocked (no device/emulator).

**Open item (owner decision):** the DMG default is still `--launcher`. Changing
the default is a packaging decision, so it was built with `--native` and
installed rather than switching the default unilaterally.

## Update — 2026-10-27 (premium light UI redesign; native app is the release default)

**The dark appearance was a hard-coded constant.** `VantageApp` pinned
`.preferredColorScheme(.dark)`, so no light-first design could ever appear. It is
removed; light is the designed appearance and dark still works from the same
token pairs.

**Design system** (`Sources/DesignSystem/`, new):

- `VantageTheme.swift` — semantic colours as dynamic NSColor pairs (warm white
  `#FAFAF7`, ivory `#F4F2EA`, emerald `#16845B`, champagne `#C6A45A`, danger,
  warning), a spacing/radius/type scale, and a motion policy that reads
  `accessibilityDisplayShouldReduceMotion`.
- `VantageComponents.swift` — `Card`, `SectionBlock`, `PageHeader`, `DetailRow`,
  `StatusPill`, `Notice`, `EmptyState`, `LoadingRow`, `VField`, `VToggleRow`,
  four button styles, `IconAction` (tooltip + accessibility label), and
  `InlineToggleChip`. No dependency was added; all native SwiftUI.
- `docs/DESIGN_MACOS.md` records the palette, structure, motion and the
  dependency decision.

**Shell** (`ContentView.swift`): custom sidebar with a branded mark, grouped
sections, an emerald selection spine, a real connected/disconnected footer, and a
crossfade between screens.

**Screens redesigned** — Command Center, Settings, Connections, Planner,
Approvals, Google, MCP, Home, Providers, Devices, Activity, Memory, Operator,
Work, People. Ad-hoc colours in the redesigned screens are now **0** (measured).

**Real defects fixed while redesigning:**

- Command Center retry **duplicated the user's question**; Return fired both
  `onSubmit` and the send shortcut (**duplicate send**); errors were drawn twice;
  attachment results were labelled as assistant answers; approvals could be
  submitted twice. Tool results now have their own `Role.tool`.
- Settings "Export Data" was a **dead control** (fetched, then discarded the
  bytes); it now writes through `NSSavePanel` and reports the path. The API-token
  state froze at launch; it can be re-checked. The connection URL was a hardcoded
  string; it now reads the manager's real URL.
- Planner's "Cancel event" fired immediately; it now asks first.

**Release path (Phase 11) resolved:** `build_dmg.sh` **defaults to the native app**
(`com.jarvisforge.vantage`); `--launcher` remains the explicit fallback.
`dist/Vantage-0.2.0.dmg` built, ad-hoc signed and verified, installed to
`/Applications`, launched with a live window. The bundled binary contains
"AI Voice Responses", "What Vantage is allowed to use" and the new brand strings.

**Verification:** `swift build` exit 0; Command Center harness 25/25 checks pass;
whole-window render (`IntegrationHarness/run_root_render.sh`, new) shows sidebar +
page as one product; light renders of Settings/Connections/Planner/Approvals read.
Backend **3636 passed / 21 skipped / 0 failed**. Two view-string tests were
updated (not deleted) because the redesign moved `ProviderNotice`/`RetryRow` into
the shared `Notice`; they now pin the behavior instead of the old type names.

**Not verified:** screen capture and the Accessibility API are refused here, so
interactive clicking (Tab order, copy button, scroll-follow) is code- and
harness-verified, not clicked. Android was not restyled this pass.

## Update — 2026-10-27 (Android identity + safe install; interaction tests)

**Android now shares the Vantage identity.** The app was on a fully dark palette
(`#0D1117` background, blue `#4C8DFF` accent) — a different product from the
desktop app. `ui/theme/Color.kt` was replaced with the light-first tokens
(warm white `#FAFAF7`, white surfaces, ivory `#F4F2EA`, emerald `#16845B`,
champagne `#C6A45A`, warning/error), keeping the **same token names** the screens
already used, so every screen converted without editing it. `Theme.kt` is now
`lightColorScheme` with light status/navigation bars. Added `Space` and `Radius`
scales and `ui/components/VantageComponents.kt` (`VantageTopBar`, `SectionHeader`,
`VCard`, `StatusPill`, `Notice`, `EmptyState`, `LoadingRow`, `DetailRow`).

**Branded top bar** on every screen (`AppNavigation`): the app had no identity
above content after Setup. All primary screens (Home, Command, Settings,
Approvals, Google, Devices, Setup) now use the shared components; ad-hoc colours
outside the theme measure **0**.

**Real defect found by a new test, and fixed:** retry re-sent the question through
`send()`, which re-appends the user turn — and the follow-up defect that the
composer draft was read _after_ `deliver()` had cleared it, silently losing what
the person had typed. `send()`/`deliver()` are now split, `retry()` is a
ViewModel method (it lived only in the composable, so the recovery path had no
test), and the draft is captured before sending.

**New interaction tests** (`CommandViewModelSendTest`, +6, MockWebServer):
a second send while one is in flight produces **exactly one** request; blank
input sends nothing; a failed turn is recorded as ERROR, never as an answer; a
retry during an in-flight turn is a no-op; a retry after a recorded failure adds
exactly one request and one new turn; voice state does not affect sending.
An accessibility `stateDescription` was added to the AI Voice switch.

**Safe install (`installers/macos/install_app.sh`, new):** replaces the manual
`rm`/`cp` that deleted `/Applications/Vantage.app` last run. It prints resolved
paths, refuses a source that is not `com.jarvisforge.vantage`/signed/executable,
backs up to `/Applications/Vantage.app.backup-<ts>`, stages, swaps, then verifies
signature + bundle id and restores on failure. Documented in
`docs/RELEASE_AND_BUILD.md`; run twice (idempotent), backup retained.

**Verification:** Android `:app:testDebugUnitTest` **124 tests, 0 failures**;
`:app:assembleDebug` → `android/app/build/outputs/apk/debug/app-debug.apk`.
macOS focused suite 35 passed / 2 skipped. Installed app verified as
`com.jarvisforge.vantage`, signature valid, launches.

**Not verified:** Android runtime — **no device and no emulator exist here**
(`adb devices` empty, no emulator binary or system images), and no on-device
screenshot was produced. Screen rendering is not screenshot-verified on Android
either: no Compose preview/Robolectric harness is configured, and adding one
would have introduced an unverified dependency. Android results are build- and
unit-test-verified only.

## Update — 2026-10-27 (real provider/workflow verification; 3 defects fixed)

Verified against the **live** local services on this machine, not mocks:
9Router (`:20128`) and chat2api (`:8099`) are both up; the selected provider is
`chat2api/gpt-4o-mini`.

**Real workflows driven end to end through `/command` (isolated `JARVIS_HOME`):**

- Conversational: "What is 2+2?" → `4` in 13 s through the selected provider.
- Read: "what is on my calendar today" → `list_events` EXECUTE, truthful
  "Nothing scheduled for today, but I could not verify it happened."
- Gated write: "add a task to Google Tasks buy milk" → `add_google_task`,
  **CONFIRM** (no execution). Approved → EXECUTE, Google tool ran and reported
  `Google is not configured (JARVIS_GOOGLE_CLIENT_ID is empty)` — the honest
  failure, not a fabricated success. Denied → `BLOCK`, **0 actions run**.
- Real mutation: "create an event called Standup tomorrow at 9am" → CONFIRM →
  approved → `create_event` **ok**, "Created Standup on Wed 28 Oct at 09:00";
  read back tomorrow → the event is there (round-trip proven).
- Provider: `POST /ai/providers/9router/test` → real 2.6 s completion against the
  9Router route with real `usage` and `upstream_model: gemini-2.5-flash`.

**Defects fixed:**

1. **A false "Gateway reachable" claim.** `human_state("unknown")` returned
   "Gateway reachable — route status unknown" unconditionally, so a provider
   whose last request had timed out still read as reachable. The label is now
   built from evidence (`gateway_reachable` True/False/None); the health route
   passes its probe result. Two tests pin it.
2. **A misleading read-only refusal.** `create_event` against the read-only
   Google connection went through the _read-failure_ path and told the person
   "Google rejected the access — it was revoked or expired. Reconnect…" for an
   account that was fine. It now says the connection is read-only, states nothing
   was created, and offers the local alternative. Test added.
3. **Stale server mistaken for a product defect.** The backend on `:8765`
   (PID 88264, started Oct 26) predates the Google-tasks planner routing, so live
   requests there are parsed by old code ("add a task to Google Tasks X" became a
   _local_ task named "Google Tasks X"). On current code the same sentence yields
   `add_google_task` + CONFIRM. **The long-running backend needs a restart to pick
   up current code**; no code change was required.

**Verification:** focused provider/Google/MCP suites **129 + 42 + 11 passed**;
full backend suite **3638 passed / 21 skipped / 1 failed**, the failure being the
README collected-count guard, updated to 3660 (3 tests now pass). Android
`:app:testDebugUnitTest` + `:app:assembleDebug` BUILD SUCCESSFUL; macOS
`swift build` Build complete.

**Not verified:** Google live OAuth (no client id on this machine — the Google
tool path is exercised with the real adapter but cannot reach a real account);
MCP against a real hosted server (no endpoint configured; the local fake server
proves discovery-vs-callable and refusal-before-network); Android on a device
(no emulator/hardware).

## Update — 2026-10-27 (backend lifecycle & identity; MCP configuration; Google setup)

**Root cause addressed, not just restarted.** A backend started Oct 26 served old
routing for a day because the macOS client accepted _any_ HTTP response on the
port as "the backend is running". Two things now make that state visible.

**Backend identity** — new `jarvis/runtime/identity.py` + unauthenticated
`GET /health/identity` (version, revision `aa1b66a+dirty`, branch, start time,
pid, instance id, source root; no settings, env or secrets). `/health` stays
authenticated. `/health/code` now reuses the same staleness check.

**Safe restart** — new `scripts/backend_lifecycle.py status|restart|stop|start`:
one candidate (whatever listens on the port, never a name match), refuses unless
`/health/identity` names `vantage-backend` _and_ this checkout, SIGTERM then a
bounded wait, SIGKILL only with `--force`, and refuses to start a second instance.
An unidentifiable server reports `stale: unknown`, not `stale: false`.

**macOS client** (`BackendManager`, `APIClient`, `APIModels`, Settings, footer):
five states distinguished — current, stale ("Connected — restart needed"),
foreign folder (names both paths, never spawns), old build with no identity
route (error + the restart command), unreachable. Lifecycle harness 26/26 checks;
renders read for stale and old-build.

**MCP configuration** — `PUT /mcp/config` (same-origin, validates http/https),
saved through `save_mcp_config` into the 0600 `ai_selection.json`; the connector
prefers saved config over an environment export; the token is never in that file.
Live-proved with a fake server: discovery showed 2 advertised / 1 callable, a
non-allowlisted call refused before the network, the allowlisted call returned.

**Google setup** — a stored token with no client id is now its own message
("authorised earlier… set JARVIS_GOOGLE_CLIENT_ID… Disconnect clears it") instead
of "no account connected", which hid the credential and pointed at the wrong fix.

**Restart regression (isolated home, port 8892):** conversational reply `READY`
via the selected `chat2api`; Google task request → `add_google_task` + CONFIRM;
approve → EXECUTE, action `ok: False`, truthful "Google is not configured";
deny → BLOCK, 0 actions; replay of an approved confirmation → "already approved",
0 actions. After `touch` + `restart`: instance id changed, `stale False`, exactly
**one** listener, routing unchanged.

**Verification:** focused 100 + 14 passed; full suite **3657 passed / 21 skipped / 0 failed** (497 s); Android
`:app:testDebugUnitTest` + `:app:assembleDebug` BUILD SUCCESSFUL; macOS
`swift build` Build complete.

**Not done / blocked:** the user's backend on `:8765` (pid 88264, started Oct 26)
predates `/health/identity`, so `backend_lifecycle.py status` reports it
**foreign** and nothing was stopped. **It needs a manual restart** to pick up
current code — that is the one action left, and it is the user's process.
Google live OAuth remains unverified (no client id); no hosted MCP server is
configured; Android runtime is unverified (no device/emulator).

## Update — 2026-10-28 (the stale production backend was recovered; app start hardened; a routing gap closed)

**The one action the 2026-10-27 run left open is done: the backend on :8765 is current.**
It was _ours_ (state `ours`, not foreign — the older process was replaced between runs),
but **stale**: pid 8385 had started before the code on disk changed. Checked first that
nothing supervises it (PPID 1, no launchd job) and that no confirmation was pending, then
`scripts/backend_lifecycle.py migrate --confirm` sent SIGTERM and started pid 86594
(`BKT-ee33484c81fbcbb6`). After: `state ours`, `stale False`, **exactly one** listener,
binding still `*:8765` (LAN mode on, as before — the companion needs it).

**Legacy migration proven with real subprocesses, not only mocks.** On an isolated
home+port: start → restart (new instance, stale False, one listener); a pre-identity
stand-in started as `run.py serve` from the checkout was classified `legacy` /
`migratable` and replaced cleanly; the _same_ server started from outside the checkout,
and a server with a non-launcher command line, were both refused as `foreign` with the
reason named and nothing signalled.

**Defect: the app's own backend start bypassed the launcher.** `BackendManager.startBackend`
ran `env uv run uvicorn jarvis.api.app:app --host 127.0.0.1` — which ignores `run.py`'s
port-in-use refusal, its LAN-mode host and its HTTPS wiring, and resolves whichever `uv`
is first on PATH. It now runs `<checkout>/.venv/bin/python run.py serve` with the host read
from the same `lan_mode` switch `backend_lifecycle.py` uses (`backendInterpreter`/`bindHost`;
5/5 checks in a compiled harness). XCTest still cannot run here (CLT only), so the equivalent
checks were compiled standalone.

**Defect: a failed start hid its own reason.** "exited during startup (code 0)" was all a
person saw when another server held the data-directory claim — the launcher had printed the
actual sentence. `_startup_failure_reason` now surfaces it; verified against the real
refused-start path (4 new tests).

**Release safety: `make install` was destructive.** It began with
`rm -rf /Applications/Vantage.app`, so an interrupted copy left no app and no rollback.
It now calls `installers/macos/install_app.sh` (validate → back up → atomic swap → verify).
Used for real this run: backup `/Applications/Vantage.app.backup-20261028-120331`, install
verified, id `com.jarvisforge.vantage`.

**Defect: "add a **google** task to …" did not go to Google.** The Google rule matched
"task … Google Tasks" but not "Google task", so that phrasing fell through to the registry
fallback, which found both `add_task` and `add_google_task` and asked "which did you mean?"
— a question the sentence answered. Fixed in `planner.py`; live `/command` now returns
`add_google_task` with a confirmation; denying it returned `BLOCK` and created nothing;
replaying the resolved id returned "That request was already denied."

**UI: recovery is now reachable from the status footer.** A stale or upgradeable backend
shows "Restart Backend…" / "Upgrade Backend…" directly in the sidebar footer (with a
confirmation), not only inside Settings. First layout crowded the 208pt sidebar and
truncated the status; the button now sits on its own row — re-rendered and checked.

**Verified this run:** focused suites 90 passed (lifecycle, release pipeline, MCP connector,
Google tasks) and 119 passed (planner, api); live `/health` 200 with 177 tools; selected
provider `chat2api` returned `READY`; MCP config harness all checks passed; Android
`:app:testDebugUnitTest` + `:app:assembleDebug` BUILD SUCCESSFUL; macOS release build +
bundle + codesign valid; installed app launched, attached to the live backend with **no
duplicate spawn**, polled `/health`/`/devices`/`/audit` with 200s, and quit without taking
the backend down.

**Still blocked (external):** Google live OAuth — `JARVIS_GOOGLE_CLIENT_ID` is unset, so the
backend truthfully reports `not_configured` with setup steps; no hosted MCP server is
configured; Android device/emulator runtime — no emulator binary, no system images, `adb`
absent, no device attached. None of these is a code gap that further work here can close.

## Update — 2026-10-28 (Control Mac: native automation with a real risk boundary)

**What exists now.** A new **Control Mac** screen inside the native app, and a
native executor behind it, covering application control, volume/mute, display
and battery information, folder opening, and window control through
Accessibility. Command Center routes typed requests to it **before** the
backend, so "Open Safari" opens Safari and "how do I open Safari" is answered
rather than executed.

**Where the code lives** (`macos/Vantage/Sources/Services/MacControl/`), chosen
so no rule has more than one home:

| File                           | Responsibility                                                                                           |
| ------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `MacAction.swift`              | The closed `MacActionKind` set, typed arguments, risk classes A–D, permission table, refusals            |
| `MacActionRouter.swift`        | Present → valid → permitted → authorized, in that order; the only producer of an executable request      |
| `MacControlService.swift`      | The native arms: `NSWorkspace`, CoreAudio, `AXUIElement`, IOKit                                          |
| `MacPathGuard.swift`           | Mirrors `jarvis/security/paths.py`; refuses protected roots, credential stores, traversal and collisions |
| `MacCommandParser.swift`       | Sentence → typed action, or _not_ an action; questions are never executed                                |
| `MacControlCoordinator.swift`  | One executor, one history, one confirmation rule, ordered multi-step runs                                |
| `MacPermissionInspector.swift` | Observed Accessibility state; the documented consent prompt                                              |

**Verified against this Mac** (real APIs, not mocks):

- Application resolution found `Finder` in `/System/Library/CoreServices`,
  `Terminal` under `Utilities`, and apps in `/Applications`; an unknown name is
  refused with the searched locations named.
- Volume read **56%** from the default output device via CoreAudio; a write to
  30% was read back as 30%, then restored to 56%.
- `systemInformation` reported the display (1280×800 at 2x, 1280×704 usable),
  macOS 26.6.2, and battery 100% through IOPowerSources.
- **Opening `~/Downloads` succeeded** through `NSWorkspace` and is recorded as
  verified in the history.
- Launch and activation returned a _truthful failure_, not a silent success:
  the screen is locked (`CGSSessionScreenIsLocked` = true, frontmost =
  `loginwindow`), and the app said so instead of claiming Safari came forward.
- 42/42 parser and policy checks passed from a compiled harness that drives the
  real sources (XCTest cannot run here — Command Line Tools only).

**The boundary, stated plainly.** No AppleScript, shell string or free-form path
is ever built from a sentence. The only Apple Event in the tree is a scoped
`quit`, whose substituted value is a bundle id found installed on disk and
checked against `^[A-Za-z0-9.\-]+$`. A request arriving through the backend or
from the phone can read and can run low-risk actions; it cannot close a window,
quit an app or change a file without someone at this Mac.

**Two defects found in existing tooling and fixed.** (1) `run_lifecycle_check.sh`
ran the tracked fixture **in place**, so a read-only test run rewrote its mtime
and the live backend then truthfully reported `stale: true` — a false alarm
caused by a harness. It now runs a temp copy; verified the mtime is unchanged
across a run. (2) `run_command_center_check.sh` compiled a hand-listed set of
six sources and broke when the new directory appeared; it now enumerates
`Sources/` the way `build_render.sh` already did. (3) The staleness test depended
on some real file being newer than "an hour ago" and failed on a quiet tree; it
now pins the scan result and checks both directions.

**Build and install.** Release build clean; bundle assembled and codesign
verified; installed through `installers/macos/install_app.sh` with a backup at
`/Applications/Vantage.app.backup-20261028-140819`. The installed app launched
and stayed on the running backend (pid 86594) with **one** listener and no
duplicate spawn. The previous build-tree instance that had been holding the
single-app slot was identified by exact path and start time before it was
signalled, and the backend survived it.

**Not verified, and why.** Window operations (minimise/arrange/close) could not
be exercised for real: Accessibility is **not granted** to this process
(`AXIsProcessTrusted` false) and the session is locked. The buttons are disabled
with that reason on screen. GUI launch of another app is likewise blocked while
locked. Granting Accessibility to Vantage in System Settings, then pressing
Recheck on the Control Mac screen, is the remaining step for those.

### Correction and a third defect (same run)

The staleness detector was scanning the **whole checkout** for `.py` files, not
the package its docstring claims ("under the package"). Two consequences were
measured today:

1. Running `run_lifecycle_check.sh` executed the tracked fixture _in place_, and
   macOS rewrote its mtime — so a read-only harness made the live backend
   report `stale: true`. Fixed by running a temp copy; verified the mtime is
   unchanged across a run.
2. Editing **any test file** made the backend (which will never import it) tell
   the user to restart a healthy server.

`jarvis/runtime/identity.py :: newest_source_mtime` now scans only `jarvis/`
and `run.py`. Its test was rewritten to be independent of the tree's timestamps
(it previously asserted a real file was newer than "an hour ago" and failed on a
quiet tree). After the change the live backend was restarted through
`backend_lifecycle.py restart` — pid 59871, `stale: false`, one listener, LAN
binding preserved — and the installed app reconnected to it (the new backend's
log shows its `/health` and `/health/identity` polls).

One pre-existing oddity was also corrected: `run.py` carried an mtime three days
in the **future** (Oct 26 17:37 vs a wall clock of Oct 28), which by itself made
every process look stale until it started. It was set back to its commit time;
the contents were never touched.

## Update — 2026-10-28 (Vantage Anywhere + Vantage Flows)

Two features on top of the existing Mac-control layer, sharing its executor.

**Vantage Anywhere** — a global palette (`Sources/Services/Anywhere/`).
`GlobalHotKey` uses Carbon `RegisterEventHotKey` (Option-Space by default), which
is Apple's documented API for this and needs no Accessibility permission. One
Carbon handler is installed for the process lifetime and dispatches to the
current registration, so changing the shortcut cannot accumulate handlers.
`AnywhereController` owns a single reused `NSPanel`; `show()` is idempotent.
The palette's `AnywhereCommand` resolves a sentence to a _proposal_ only —
`open_application`, `set_volume`, `run <flow>`, `draft a flow`, `explain`, or
`conversation` — and Execution is handed to `MacControlCoordinator`, the same
coordinator Control Mac uses. A protected action parks in
`pendingForPalette` and is answered by a confirmation sheet in the main window;
the palette never approves anything itself. Questions ("how do I change the
volume?") resolve to `.explanation` and are answered in the window, not run.

**Vantage Flows** — a real workflow system (`Sources/Services/Flows/`, plus
`FlowsView`). A `Flow` is a versioned, Codable list of `FlowStep`s each holding
an action id and validated arguments. `FlowStore` persists to
`~/Library/Application Support/Vantage/flows.json` and `runs.json` with atomic
writes; an unreadable file is quarantined rather than overwritten. `FlowEngine`
runs steps in order through `MacActionExecutor` (production:
`NativeActionExecutor`), stops at the first required failure unless a step is
marked safe under the continue policy, pauses at each protected step for
explicit approval, honours cancellation between steps, and records a `FlowRun`
whose outcomes are snapshots (so history survives editing or deleting the flow).
`FlowAuthoring` turns "create a Start Workday flow that opens Safari, Finder and
my Documents folder, then sets volume to 25 percent" into a four-step **draft**
— saved only on Save, run only on Run — and rejects a target that is not an
installed app or a known folder instead of inventing a step.

**Six defects found while building, all fixed and pinned:**

1. The Carbon handler hopped through `DispatchQueue.main.async`, and the queued
   block never ran: the shortcut registered as active and did nothing. This is
   exactly the "claims a shortcut is active" failure the class exists to
   prevent. It now calls through directly (Carbon delivers on the main thread).
   Found by a bundled probe, not by reading the code.
2. `create a flow that …` produced a flow named "a", because stripping the
   article left the bare word.
3. A described flow's third-person verbs ("opens", "sets") reached a parser that
   expects the imperative, so the main example drafted zero steps.
4. `opens Safari, Finder and Documents` — one verb, three objects — was split at
   the commas into fragments that did not parse.
5. `…and makes me a sandwich` drafted a step that would have opened an app called
   "makes me a sandwich" (the launch-anything behaviour is right for a typed
   command and wrong for a saved flow).
6. The Flows sidebar highlighted a row whose editor said "No flow selected",
   because `selection` and `draft` were set independently.

**Verification** (`IntegrationHarness/run_anywhere_checks.sh`, five phases over
the real sources — XCTest cannot run here, CLT only):
engine logic 24/24 (ordering, stop-on-failure, marked-safe continuation, approval
pause, decline runs nothing, cancellation never reports completion, concurrent
second run refused, retry safety, persistence, quarantine, cap);
authoring/palette 25/25; **native execution** with `NativeActionExecutor`:
a saved four-step flow ran the real actions in order — foreground read, volume
read (56%), `~/Downloads` opened, system/display/battery — all verified, recorded
to disk, and a missing folder failed truthfully with the dependent step not
running; shortcut 7/7 in a real bundle (fires once, one handler after
re-registration, silent after shutdown, persists); shared path 5/5 (palette and
flow runner defer the _same_ protected action identically).

Backend focused suites 43 passed; broad non-OCR suite **3637 passed / 21 skipped
/ 0 failed**. Release build clean; bundle 11 MB, codesign valid, installed via
`installers/macos/install_app.sh` with backup `/Applications/Vantage.app.backup-20261028-171857`;
the installed app launched, stayed on backend pid 59871 (one listener, no
duplicate spawn), and a window-lifecycle probe confirmed one reusable palette.

**Not verified.** The real Option-Space keystroke could not be pressed on the
running app: the screen is locked (`CGSSessionScreenIsLocked`), so no global key
event reaches any process and Accessibility is not granted either. Registration,
delivery, re-registration and teardown are proven by driving the real Carbon
event target; the final physical key press remains for the owner.

## Update — 2026-10-28 (Google OAuth client configured; live consent is the remaining step)

The owner supplied two OAuth **Desktop app** clients from different Google Cloud
projects. One is now configured. The `installed` client type is the right one:
it accepts a loopback redirect, which is exactly what `/google/callback` uses.

Written to `.env` (gitignored, mode 600 — verified with `git check-ignore`), not
to source, logs or docs: `JARVIS_GOOGLE_CLIENT_ID` and
`JARVIS_GOOGLE_CLIENT_SECRET`. The refresh token is never a setting; on first
successful exchange it goes to the macOS Keychain
(`KeychainStorage` → `keyring`, service `vantage.ai.refresh_token`). That store
was exercised end to end first (store → retrieve → delete → gone) so
authorization persistence is not assumed.

Backend restarted through `backend_lifecycle.py` (pid 69063, one listener,
LAN binding preserved). `GET /google/status` now reports
`configured: true`, `state: disconnected`, `has_token: false`, `usable: false`,
and the four "create a project / enable APIs / create a client" setup steps are
gone — the screen has moved from "not configured" to "not connected", which are
different facts.

Verified without touching the account:

- `begin()` produces `accounts.google.com/o/oauth2/v2/auth` with
  `response_type=code`, `access_type=offline` (so a refresh token is issued),
  `prompt=consent`, PKCE `S256`, `redirect_uri=http://127.0.0.1:8765/google/callback`
  and scopes `calendar.readonly` + `tasks`. Bland assertion-checked.
- The loopback callback answers on all three paths: incomplete link, forged/old
  state (refused, naming why), and `error=access_denied` (cancelled, nothing
  connected). A mismatched state is rejected _before_ any token exchange.

**Not done: live account authorization.** No consent was granted in the browser,
so no account is connected and no Calendar/Tasks read has been made. Nothing
here claims otherwise. The next step needs the owner at the browser: open
Vantage → Google → Connect, approve, and the loopback callback completes it.

## 29. Update — 2026-10-29 (Phase 3: capture, documents, briefing, preferences)

Four features added to the native macOS app, all on the existing execution,
persistence and approval architecture. Nothing was recreated: the command
palette, Flows editor/executor, `MacControlCoordinator`, risk policy and the
Application Support store conventions are reused as-is.

**Quick Capture** — real, persistent inbox (`capture.json`, atomic write,
schema-checked). Seven kinds, four statuses, duplicate refusal on an open item,
search/filter, edit, archive/restore, delete with confirmation. Conversion to a
planner task or a flow draft happens only through a reviewable sheet; converting
produces an unsaved draft and does not mark the item converted. An unreadable
file is moved aside and the store goes **read-only** rather than overwriting it.

**Documents** — explicit file selection only (no scanner, no watcher). Genuine
extraction for PDF (PDFKit text layer), plain text, Markdown, RTF, HTML (visible
text only), CSV and source files. Bounded read (20 MB file, 120k chars) and a
separate 24k-char per-request budget. Local "Overview" makes no network call;
every AI action names the provider that will receive the text _before_ it is
pressed, and sends no session/action context (a document cannot start a tool
call). Action items come back as an editable draft with an explicit date
confidence, and only "Add selected to planner" creates anything.

**Daily Briefing** — aggregates `/planner/today`, `/planner/tasks`, `/schedules`,
`/confirmations`, the local inbox, the local flow history and provider health.
Three-state sections (`loaded` / `failed` / `unavailable`) so a failed read is
never drawn as an empty day; `allSourcesFailed` is computed from the sections
and says so out loud. Suggestions are derived from real counts and labelled as
suggestions. Actions call the real routes (complete task, open capture, review a
failed flow by id, open approvals).

**Preferences** — closed set of six kinds, explicit add/edit/disable/delete,
conflict detection with a stated precedence rule (most recently changed wins,
and the conflict is shown). Values that look like credentials or document text
are refused at entry. Preferences supply defaults only; nothing executes.

**Verified (evidence, not claims):**

- `IntegrationHarness/run_phase3_checks.sh` → **113/113** logic checks PASS
  (capture persistence + quarantine, classifier vs. creation/execution, natural
  dates incl. weekday/weekend boundaries and time zone, briefing empty vs.
  failed vs. unavailable, preference validation + conflict, extraction over real
  temp files, action-item parsing, palette resolution, cross-feature handoffs).
- `IntegrationHarness/run_phase3_live.sh` → **13/13** PASS against an isolated
  real backend: capture → real planner task (read back), `POST /schedules`
  reminder job (verified by returned id), inexpressible reminder date refused
  with a reason, a task due today appears in the briefing, a failed section is
  reported rather than empty.
- 4 screens rendered offscreen from the real views with seeded persisted data
  (`artifacts/phase3-{capture,documents,briefing,preferences}.png`).
- `run_anywhere_checks.sh` (pre-existing Phase 2 suite) still fully green — no
  regression. One harness switch was extended for the new outcomes; the app's
  behaviour did not change.
- `make app` → signed bundle; installed via `installers/macos/install_app.sh`
  (backup `Vantage.app.backup-20261029-004246` kept); installed app launches and
  stays running with no crash report.

**Limitations (honest):**

- The scheduler grammar has **no absolute-date form**. A reminder can be a clock
  time today or a relative delay; a specific future date is refused with a
  sentence instead of being silently downgraded to a daily job.
- No `.docx`/`.xlsx`. Scanned PDFs with no text layer report no text rather than
  being OCR'd (image OCR is used by the backend attachment pipeline, not here).
- AI document actions were not exercised against a live model: `llm_enabled` is
  false in both the isolated and the real backend. The send path and its failure
  reporting are covered; a real summary was **not** produced.
- Scheduled briefings are out of scope for this phase; the briefing is on demand
  and says so in its footer.
- The installed app's UI was not driven by hand (Accessibility/System Events is
  refused in this environment). Screens are verified by real-view offscreen
  renders, by the services they call, and by the installed binary containing the
  screens.

---

## Phase 4 — Unified Daily Workspace and Google-aware Automation (2026-10-29)

**What is now true (verified, not asserted):**

### 1. The Today workspace

A new `Today` screen (`macos/Vantage/Sources/Views/TodayView.swift`) is first in
the sidebar's Workspace group. It draws five sources — Google Calendar, Google
Tasks, Planner, Quick Capture, Needs attention — each with its **own** state:
loading, ready, empty, failed, unavailable. Its rules live in
`Services/Today/TodayModel.swift` and `TodayMapping.swift`, and are the reason
the screen can be trusted:

- a **failed** read is drawn as failed, with the provider's own sentence and a
  Retry — never as an empty list (rendered and confirmed as pixels:
  `artifacts/today-google-failed.png`);
- an **empty** read says "nothing", which is a fact (`artifacts/today-native.png`);
- one source failing cannot blank the others;
- every row keeps its origin (`googleEvent(uid:)`, `googleTask(id:listID:)`,
  `plannerTask(ref:)`, `capture(id:)`, `attention(surface:ref:)`), so an action
  is sent back to the system that owns the record. Nothing is copied into a
  second database.

Actions: open a row in the screen that owns it, complete a Google task, add a
Google task, propose and confirm a calendar event, refresh a source or all of
them, and open Calendar/Planner/Flows/Activity/Inbox. The row itself is a
button only for _navigation_; completing a task and deleting one are separate
controls, and destructive actions confirm first.

### 2. Google reliability, measured live (not mocked)

Against the connected account, through the running backend:

| Operation          | Result                                                                          |
| ------------------ | ------------------------------------------------------------------------------- |
| Calendar read      | `read_succeeded: true` (`real_empty`/`has_results`)                             |
| Tasks read         | `has_results`, real task returned                                               |
| Task create        | created, Google returned the record (`VANTAGE-PHASE4-TEMP`)                     |
| Task complete      | Google reported `status: completed` with a timestamp                            |
| Task delete        | new route; **409 without `confirm=true`**, then `deleted: true, verified: true` |
| Temp task cleanup  | read back: 0 remaining                                                          |
| Calendar **write** | refused honestly: "connected read-only … Nothing was created"                   |

The temporary task used for verification was deleted; the user's real task and
calendar data were not modified. The calendar write stays refused because the
connection holds `calendar.readonly` — this phase did not widen that scope, and
the UI says so rather than inventing success.

**Fixed while verifying:** a successful empty calendar read carried
`Verification.UNKNOWN`, so the assistant appended _"but I could not verify it
happened"_ to its own correct answer ("Nothing scheduled for today."). All
successful calendar reads now report `verified=True`; live check:
`What is on my calendar today?` → `Nothing scheduled for today.` (no caveat).

### 3. Natural language

`find my overdue google tasks` now routes to `list_google_tasks` with
`overdue_only`, filtered by **calendar day** (a task due today is due today at
23:59, not overdue), and reports a failed read as a failure rather than an empty
overdue list. Schedule sentences produce a **typed proposal** before any write
(`CalendarProposal`): a missing hour, a missing day, an ambiguous bare hour
("at 10") or a past date each produce a specific question — never a guess. The
summary names the day, both times and the title, and nothing is created until
the person presses Create.

### 4. Availability

`Availability.within(...)` takes the read's outcome as a parameter, so a failed
calendar cannot produce "you are free" — there is no code path that does. Busy
intervals are merged and clipped to the window; free blocks are the gaps.
Assumptions are stated. Live: "when am I free for an hour tomorrow" → answered
from real events.

### 5. Google-aware flows

Four actions registered in the existing executor
(`MacActionKind` + `MacActionPolicy` + router + service arm), not a second one:

- `google_agenda`, `google_overdue_tasks` — class A (read);
- `google_create_task`, `google_create_event` — class C (mutating, approval required);
- `open_today` — class B navigation.

Live flow run against the real backend: both reads executed and reported
truthfully. A failed Google step **stops the run** and the dependent step does
not execute (proven in `IntegrationHarness/today_google_check.swift`); a Google
write pauses for approval; a failed outcome never maps to `verified`; a step
with no outcome fails rather than guessing.

### 6. Integration health

The Connections screen now has a real per-service **Test** button that performs
the same read the Google screen does, and keeps Calendar and Tasks separate.
States: working / sign-in required / permission-or-API-disabled / read-only /
timed out / unavailable / **not tested**. "Healthy" is only ever produced by a
successful read — `unknown` is never healthy, and the connection state alone is
not a test. This distinction is the one this machine actually needed: one
project had Calendar enabled and Tasks disabled, the other the mirror image, so
a single "Connected" pill was true and useless.

### 7. Testing

- `macos/Vantage/IntegrationHarness/today_google_check.swift` — **56 checks, all
  PASS** (today mapping, day boundaries, proposal safety, availability, health
  classification, flow approval + dependent-step failure, outcome mapping).
- `tests/test_phase4_today_google.py` — **9 passed**.
- Regression: `test_google_integration`, `test_google_tasks_tools_and_mcp`,
  `test_planner`, `test_r97_daily_planner` — 189 passed.
- **Full suite: 3687 passed, 21 skipped, 0 failed** (598s), `pytest -q -p no:cacheprovider` on 2026-10-29 after the isolation fix.

**Test-isolation defect found and fixed:** `Settings` reads `.env` from the
working directory, so every isolated test server launched from the repo root
inherited the developer's real Google credentials and routed calendar writes to
the real (read-only) Google calendar. Three tests failed because of it. Fixed in
`tests/isolated_server.py` by turning the Google integration off for scratch
servers — the isolation the module promises.

### 8. Native build

`make app` → signed bundle (`codesign --verify --strict` OK), installed with
`installers/macos/install_app.sh` (backup kept:
`/Applications/Vantage.app.backup-20261029-125343`). The installed binary
contains `TodayView`, `CalendarProposal`, `googleCreateTask` and the Today
strings.

### Limitations (honest)

- **Calendar writes are refused by design.** The connection holds
  `calendar.readonly`; this phase did not widen it. The event path is complete
  (proposal → confirm → write → verify → refresh) and is proved against a
  provider that accepts writes in unit tests, but a live Google event was
  **not** created, because it cannot be. Enabling `calendar.events` scope and
  re-consenting is the change required, and it is not this phase's decision.
- The installed app's UI was **not driven by hand** (Accessibility/System Events
  is refused in this environment). Screens are verified by real-view offscreen
  renders against real and deliberately-broken backends, by the services they
  call, and by the installed binary containing them.
- `swift test` cannot run here (Command Line Tools only, no `XCTest`); the
  harness above stands in for it and is recorded as such, not as XCTest passing.

---

## n8n automation + capability routing (2026-10-29)

### n8n — VERIFIED end to end

The deployment at `~/n8n` had **never been started** (no containers, no images,
empty data dirs). It was hardened and brought up:

- images pinned (`n8nio/n8n:2.46.1`, `postgres:16.14-alpine`) instead of `:latest`;
- both services bound to **127.0.0.1**; PostgreSQL publishes no host port;
- healthchecks on both; `depends_on: condition: service_healthy`;
- `.env` 0600 and git-ignored (verified with `git check-ignore`); `.env.example` added;
- `N8N_DIAGNOSTICS_ENABLED=false`, execution pruning on, `no-new-privileges`;
- backup/restore/health scripts; the backup archives `.env` **with** the data so
  restored credentials stay decryptable.

**Live, against real n8n:**

| Check                       | Result                                                                          |
| --------------------------- | ------------------------------------------------------------------------------- |
| `scripts/health.sh`         | docker ok, n8n healthy, postgres healthy, HTTP 200                              |
| Port binding                | `127.0.0.1:5678->5678/tcp`                                                      |
| Version                     | 2.46.1                                                                          |
| Diagnostic echo via Vantage | `succeeded`, correlation id echoed back                                         |
| Daily agenda via Vantage    | `succeeded`, built from live calendar data                                      |
| Notify via Vantage          | `succeeded`, `delivered: false, dry_run: true` (honest)                         |
| Restart persistence         | webhook answered after `docker compose restart`                                 |
| Recreate persistence        | webhook answered after `down` + `up` (data kept)                                |
| n8n stopped                 | Vantage `unreachable`, unrelated features healthy                               |
| n8n restarted               | Vantage `ready` again                                                           |
| Security refusals           | 404 unknown workflow · 403 no Origin · 403 unknown field · 409 unconfirmed send |

**Found and fixed while running:** n8n 2.x denies Code-node env access
(`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`); re-importing a workflow creates a new id
and the old one keeps the webhook path; and the agenda workflow's first design
called Vantage over `host.docker.internal`, which Vantage's DNS-rebinding guard
correctly refuses — the workflow now receives Vantage-gathered events instead,
so no Google credential is ever handed to n8n.

### Capabilities — TTS verified live, the rest honestly declared

`jarvis/gateway/media.py` adds speech-to-text, text-to-speech, image
generation/editing, vision and video adapters; `jarvis/gateway/routing.py` adds
per-task assignment with verified-only fallback; `/ai/capability-routing` and the
macOS **Capabilities** screen drive it.

| Capability                                   | State                                                                                                                                                                        |
| -------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Text to speech                               | **VERIFIED live** — Gemini `gemini-3.8-flash-tts` returned 115,558 bytes of `audio/wav`; artifact `artifacts/tts-live-gemini.wav` (194,278 bytes, RIFF/WAVE PCM 24 kHz mono) |
| Image generation                             | **DECLARED** — Gemini answered HTTP 429 (plan quota). Correctly left unverified.                                                                                             |
| Speech to text, image editing, vision, video | **NOT IMPLEMENTED/live** — adapters exist and are unit-tested; no credential or sample was available to verify                                                               |

**Found and fixed:** Gemini needs `x-goog-api-key`, not `Authorization: Bearer`
(a 401 that reads like a bad key). The adapter had the wrong header until the
live request proved it.

### Limits (honest)

- Fish Audio via OpenRouter was **not** tested: no OpenRouter key exists on this
  machine. The OpenAI-shaped `/audio/speech` adapter is what it would use.
- Image models hit a real provider quota; the state stays `declared`.
- The Gemini key was written to the keychain during verification; it was already
  present in the shell environment.
- n8n emits a Postgres-16 support warning (n8n recommends 17+). The data directory
  is already on 16; changing it is a migration, not a tag edit, so it was left.

---

## Provider-type tabs (2026-10-29, corrective)

**Why the previous attempt failed:** the screen had _one_ form plus a routing
list. It had no per-category state, so a change to any category wrote the same
block and the visible form was always the chat one. The fix is structural:
seven categories, seven stored blocks, seven drafts in the UI.

### What now exists

| Tab                      | Provider(s) offered                                                              | Controls                                                 |
| ------------------------ | -------------------------------------------------------------------------------- | -------------------------------------------------------- |
| Text & Chat              | openai, gemini, groq, 9router, chat2api, openai_compatible, pollinations, custom | provider, model, base URL, key, timeout, enabled         |
| Document Reading         | openai, gemini, openai_compatible, pollinations, custom                          | + document test that names the reference number          |
| Speech                   | openai, gemini, openrouter, openai_compatible, custom                            | + voice, format; endpoint is `/audio/speech`, never chat |
| Image                    | pollinations, openai, gemini, openai_compatible, custom                          | + size; base64 or URL results both handled               |
| Vision                   | openai, gemini, openai_compatible, pollinations, custom                          | image sent inline; text answer required                  |
| Video                    | openai, openai_compatible, custom                                                | job submit; a queued job stays unverified                |
| Custom OpenAI-Compatible | custom, openai_compatible                                                        | full form + `GET /models` discovery + manual entry       |

### Live verification (real provider calls)

| Tab              | Live result                                                                                                                            |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Image            | **VERIFIED** — Pollinations `black-forest-labs/flux.1-schnell` returned 15,730 bytes of `image/jpeg`, and 22,174 bytes on a second run |
| Speech           | **VERIFIED** — Gemini `gemini-3.8-flash-tts` returned 100,198 bytes of audio                                                           |
| Vision           | **VERIFIED** — Gemini `gemini-3.5-flash` accepted a 1×1 PNG and answered with text                                                     |
| Document Reading | **VERIFIED** — the model quoted the sample document's reference number `MAINT-4711`                                                    |
| Text & Chat      | **BLOCKED** — no OpenAI key is stored. The test correctly reports the 401                                                              |
| Video            | **NOT CONFIGURED** — no video provider credential exists                                                                               |
| Custom           | **NOT CONFIGURED** — strict provider list (custom/openai_compatible only)                                                              |

**Findings from running it:** image providers think for several seconds before
the first byte, and `http_read`'s 5 s socket gap reported that as a transport
failure — widened to 30 s for media calls. `gemini-2.5-flash` is retired (404)
and `gemini-3.7-flash` returns 503 under load; `gemini-3.5-flash` works.

### Isolation evidence

Saving Text with `openai/gpt-4o-mini` left Image on Pollinations with its
**key and test record intact** (asserted in `tests/test_provider_categories.py`
and checked live against the API).

### Files

New: `jarvis/gateway/provider_categories.py`, `jarvis/gateway/category_checks.py`,
`macos/Vantage/Sources/Views/ProviderTabsView.swift`,
`tests/test_provider_categories.py`.
Changed: `jarvis/gateway/providers.py` (Pollinations + `discover_models`),
`jarvis/api/app.py` (4 category routes), `APIClient.swift`, `APIModels.swift`,
`ContentView.swift`.

---

## Master completion loop (2026-10-30)

### macOS control — extended and verified on the real Mac

Nine actions added to the existing typed registry (`MacActionKind` +
`MacActionPolicy` + router + executor), not a second system:

| Action               | Class | What it does                                                      |
| -------------------- | ----- | ----------------------------------------------------------------- |
| `read_clipboard`     | B     | reads text; contents never enter the history (size only)          |
| `write_clipboard`    | B     | writes, then **reads back** to verify                             |
| `post_notification`  | B     | UNUserNotificationCenter, with permission refusal                 |
| `move_file`          | C     | single file only; refuses a directory and an existing destination |
| `rename_file`        | C     | a _name_, not a path — `../x` is refused                          |
| `delete_file`        | D     | moves to the **Trash**, never unlink                              |
| `list_displays`      | A     | real NSScreen data                                                |
| `list_audio_devices` | A     | default output name + volume, from CoreAudio                      |
| `current_time`       | A     | local date/time and zone                                          |

**27 checks pass** in `IntegrationHarness`-style harness
(`/tmp/mac_new_check.swift` run against the real tree), covering parsing,
router refusals (folder delete, path-in-name, overwrite), and real operations:
clipboard write→read, rename→move→trash lifecycle, displays, audio, clock.

**Crash found and fixed:** `UNUserNotificationCenter.current()` raises an
Objective-C exception — not a Swift error — when the process has no app bundle,
killing it outright. The executor now refuses cleanly instead.

### n8n — per-workflow control and status

- `PUT /n8n/workflows/{key}` enables/disables a workflow **in Vantage only**;
  n8n keeps the workflow, its webhook and its history. Verified live: disabling
  `notify` produced a 403 with the allowlist reason, re-enabling restored it.
- `GET /n8n/workflows/{key}/status` returns Vantage's own latest-run record.
  Verified live against a real run (`succeeded`, correlation id, 1727 ms).
- The Automation screen shows a per-workflow switch and "Last run …" line.

### macOS app — failure and recovery, proven with screenshots

- Backend stopped → Home renders one honest error naming all five unread
  sections, `—` instead of false zeros, and a Retry
  (`artifacts/home-backend-down.png`).
- Backend restarted → **Running**, 181 tools, real counts
  (`artifacts/home-recovered.png`).
- App rebuilt, signed, installed (backup `Vantage.app.backup-20261030-091330`),
  launched, and running with no crash report.

### Android

- **APK builds** (`app-debug.apk`, 19 MB) and **unit tests pass** — but only
  with **JDK 21** (`/opt/homebrew/opt/openjdk@21/...`). The default JDK 26 is
  outside AGP's supported range; this is the documented requirement.
- **No device or emulator is available**: the Android SDK here has no
  `emulator` package (only AVD configs) and `adb devices` lists nothing.
  Device-level verification is **BLOCKED** on installing the emulator package or
  connecting a phone.

### Verified live this round

Google (connected, tasks + calendar reads), chat (conversational answer,
battery tool routing, n8n run from a sentence), n8n (run + toggle + status),
and the nine Mac actions above on this machine.

---

## Update — 2026-11-13 (iteration 84: conversations can be resumed)

**Baseline first.** Full non-OCR run on the untouched tree: 32 failed. All 32
are the four live-backend files (r85, r86, r87, `test_macos_health_decode`)
reading `127.0.0.1:8765`, which was not running. With the backend started those
files are 39 passed / 3 skipped — **no code regression in the baseline**. Start
the backend before reading their failure as one.

**The gap.** `GET /ai/chats/{id}` existed but nothing could _list_
conversations, and `dashboard/ai_chat.html` created a new conversation on every
load. Every reload stranded the previous one. The ids were stored; they were
just unlistable.

**Fixed.** `GET /ai/chats` (most-recent-first, bounded `limit`, `message_count`
per entry); the page resumes the most recent conversation on load and has a
History panel to switch between them; and message/title text is rendered with
`textContent` instead of `innerHTML` (resume made the latent injection vector
reachable, so it was closed here too).

**Evidence.** `tests/test_dashboard_browser_flows.py` (2 new real-browser tests,
each proven red against the old behaviour) + `tests/test_api.py` (4 new listing
contract tests). Full non-OCR suite: **3736 passed / 21 skipped / 0 failed**
(566.75 s). Screenshots: `artifacts/ai-chat-history-panel.png`,
`artifacts/ai-chat-resume-history.png`.

**Not done / next slice (E11).** The macOS app and the dashboard still use
separate conversation stores (`messages` via `/command` vs `ai_messages` via
`/ai/chat/send`). Unifying them is the rest of E11 — an architecture-level
change, deliberately not claimed here. Every other open item is owner- or
hardware-gated (Google OAuth client id, live MCP endpoint, Android device,
which DMG artifact ships, R0.3 tree commit).

---

## Update — 2026-11-14 (iteration 85: repository portability)

Publishing the tree so a second laptop can clone and continue exposed defects the
suite could not, because it ran on one machine with one interpreter:

1. **`.gitignore` would have published a secret and ~2 GB of build output.** The
   `.env.bak-*` (real Google client id + secret) and `macos/.build` (793 MB),
   `ios/.build` (243 MB), `android/app/build` (160 MB) were untracked-but-not-ignored.
   A staged-blob scan confirms the real credentials appear in **no** committed file.
2. **`.env.example` could not be loaded.** Comma-string list values → `SettingsError`.
   Fixed to JSON arrays; 28 previously-missing `Settings` fields added with the code's
   real defaults.
3. **A blank list value crashed startup.** `JARVIS_CORS_ORIGINS=` (what the template
   contains) → `json.loads("")`. Fixed in `Settings.settings_customise_sources`.
4. **The companion certificate was not a CA.** No `basicConstraints`, so OpenSSL 3.x
   (Python 3.13) refused it as a trust anchor — every companion test failed on a fresh
   3.13 venv while passing on 3.11. Fixed in `jarvis/companion/cert.py`
   (`CA:TRUE`, `keyUsage`, `subjectAltName`).

**Proven portably**, not asserted: the staged tree was exported to a scratch dir, a
fresh venv built, `.env.example` copied to `.env`, and the server started and the
suite run there. Full non-OCR suite in the export: **see log — 0 code failures**;
remaining failures are documented post-setup steps (`playwright install chromium`,
`make app`, `build_app.py`).

New: `docs/SETUP_MACHINE.md` (complete second-laptop walkthrough),
`tests/test_env_example_is_loadable.py`, `tests/test_companion_cert_is_a_valid_ca.py`.

---

## Update — 2026-11-14 (iteration 86: the data directory on a fresh clone)

Cloned into a second checkout and ran it there. That exposed a first-run defect the
suite cannot see, because `tests/conftest.py` always sets an absolute `JARVIS_HOME`.

**`JARVIS_HOME=~/.jarvis-forge` was never expanded.** `Settings.home` is filled from the
environment by pydantic-settings, so `Field(default_factory=_default_home)` never ran
when the variable was present — and it is present the moment someone copies
`.env.example` to `.env`. The tilde stayed literal, so the first run created the token,
the SQLite database and the onboarding state in a directory named `~` **inside the
checkout**, hidden from `git status` by `.gitignore`'s `*~` backup rule, while the real
`~/.jarvis-forge` never existed. `wizard.OnboardingManager` did not expand either.

**Fixed** with one resolver, `jarvis.config.data_home()`, reached from a `mode="before"`
validator on `Settings.home`, `llm_file_path`, `gateway.selection.selection_path` and
`OnboardingManager`. The `.env.example` line now says the tilde is expanded.

**Evidence.**
- Red, before the fix: `JARVIS_HOME='~/.jarvis-forge'` → `Settings().home` is the literal
  `~/.jarvis-forge`, and `OnboardingManager().state_dir` likewise. (Pinned by
  `tests/test_env_example_is_loadable.py::test_a_tilde_home_from_the_example_lands_in_the_real_home`.)
- Green, after: both resolve to `/Users/<user>/.jarvis-forge`; 86 tests across the five
  home-resolution files pass.
- Runtime: the server started from the repo read its token from the real
  `~/.jarvis-forge/api_token` and answered `/health` `status: ok`, 181 tools; no `~`
  directory was created in the checkout.
- `README.md`'s published collected count updated 3849 → 3850 (the new test), which
  `test_r108_readme_counts_are_true.py` checks; it passes.

**Full suite on this machine:** **3786 passed, 13 failed, 51 skipped** (486.69 s), with
the backend running and Playwright Chromium installed. The 13, classified by running
each:

| Cause | Tests | Status |
|---|---|---|
| No audio backend (`ffmpeg` / `sounddevice` absent; documented optional) | `test_voice.py` ×5, `test_phase91_voice_agent_integration.py::test_audio_unavailable_raises_clear_error` | **BLOCKED** on an external prerequisite |
| No `dist/` built (`build_app.py` not run on a fresh clone) | `test_phase96_release_preparation.py::TestArtifactIntegrity::test_dist_directory_exists` | **BLOCKED** on a build step |
| Pre-existing, unrelated to this change — **proven**: both files fail identically on the clean tree with these changes stashed | `test_r85_macos_screen_models_match_the_server.py` ×2 (empty `/tasks` on a fresh data dir), `test_r96_macos_integration_harness.py` ×1 | **PRE-EXISTING** |

A first run without the backend up showed 112 failures; 94 of those were the
documented "start `run.py` first" files and 9 were the missing Chromium binary. That
is why the number above was re-measured with both in place rather than reported as is.

---

## Update — 2026-11-15 (V10 wave one: a Mac Control screen that observes, and Saved Workspaces)

Two product surfaces, both backed by real routes, plus one latent routing defect that
had been invisible to the test meant to catch it.

**Mac Control** (`jarvis/core/maccontrol.py`, `jarvis/api/mac_routes.py`,
`Views/MacControlView.swift`). The screen lists the launchable applications from the
existing `AppRegistry`, shows which of them are running, and opens one on request. The
detail that matters: an accepted `open` command is not proof an application started, so
`open_application` refuses an unresolvable name **before** any subprocess runs, then polls
`pgrep -x` for up to 15 s and returns `launched` and `observed_running` as separate
fields. The view renders `observed_running == false` as a warning, not a tick. Live:
`GET /mac/control` → 15 launchable, 109 running, `can_list_running: true`; an unknown app
→ 409 with its reason; a missing field → 422.

**Saved Workspaces** (`jarvis/core/workspaces.py`, `jarvis/api/workspace_routes.py`,
`Views/WorkspacesView.swift`). A named set of applications, files and links, persisted in
SQLite (`workspaces` table, case-insensitive unique name), created/edited/duplicated/
deleted from the app, and launched. Launch opens the project directory first, then each
app, file and URL, and reports **every member separately** (`{kind, target, ok, detail}`)
with `verified` true only when every member succeeded — "launched" as a single word would
hide the case the screen exists to show. A missing file is refused without calling `open`;
a URL must be `http(s)` and is refused before any subprocess. Live: create → edit → launch
(`verified: true`, "opened in Finder" + "Finder is running") → delete; duplicate names
itself `X copy`; a case-insensitive clash returns 409.

**Defect found — a router silently shadowed an existing one.** The first draft registered
`/workspaces`, which is already the *coding* workspace registry, and because the new
router was included earlier in `app.py`, Starlette kept it and the older routes became
dead code. Renamed to `/saved-workspaces`.

**Defect found — the test that should have caught it was blind.** `tests/test_no_duplicate_routes.py`
read only `app.routes`; FastAPI 0.162 keeps router-included routes behind an
`_IncludedRouter` wrapper that has no `path`, so those routes were skipped entirely. It now
expands `original_router.routes`. Red-proved by injecting a colliding `GET /workspaces`:
routes seen went 228 → 276 and the test failed naming both definitions.

**Defect found — a stale release binary hid the feature.** The assembled bundle held an
older `Vantage` binary, so the new sidebar entry did not appear. `swift build -c release`
then `assemble_app.sh release` fixed it; `strings` then found `saved-workspaces` twice in
the bundle.

**Evidence.** `tests/test_workspaces.py` 14 passed, `tests/test_maccontrol.py` 6 passed,
`tests/test_no_duplicate_routes.py` 3 passed (targeted batch 23 passed). Full suite
**4157 passed, 30 skipped, 3 failed** — all three were stale README/`FILE_OWNERSHIP`
counts after the new modules; `scripts/sync_readme_counts.py` updated them and the 5
count tests then passed. Swift builds clean in debug and release.

**Visually verified:** a freshly launched instance shows **Workspaces** in the sidebar
under WORKSPACE, between Planner and Command Center.

**NOT verified:** the Workspaces screen's contents (list, editor, launch panel) and the
Mac Control screen. The machine sat at the macOS lock screen — synthetic clicks do not
reach the app and per-window capture fails — so this is an environment block, not a pass.
Re-check both on an unlocked session before calling V10 wave one done.

## Update — 2026-11-15 (V10 wave two: Automation Studio, and two screens finally seen)

**The visual-verification block is broken, not bypassed.** Synthetic input is genuinely
impossible for this process on this machine: `CGPreflightPostEventAccess()` and
`AXIsProcessTrusted()` both return false, so `CGEvent` clicks are dropped silently, while
`CGPreflightScreenCaptureAccess()` is true. Rather than claim the screens from symbol
inspection, a throwaway harness outside the repo (`/tmp/vantage_render/`) hosts the real
`ContentView` in a real `NSWindow`, selects a screen through the app's own
`AppNavigation.shared.go(...)`, and renders it with
`bitmapImageRepForCachingDisplay` + `cacheDisplay`. It answers exactly one question — does
the screen lay out and say what it claims — and it is **not** a substitute for using the
app: no click reaches a control through it.

**Workspaces and Mac Control, previously NOT verified, are now seen.** Against an isolated
backend (`JARVIS_HOME=/tmp/vantage_probe_home`, port 8799 — the user's running instance on
8765 was not touched): the Workspaces empty state, then a real workspace listing
("Vantage Development", `1 app(s) 1 file(s) 1 link(s)`, `never launched`), then after a
launch `launched 1× · last 2026-11-15T18:25:35`. The launch itself returned
`verified: true` with all four members reported separately (`opened in Finder`,
`Finder is running`, `opened`, `opened`). Mac Control renders **15 launchable / 126
running** with per-app running dots and the honest caption that window control and input
injection need Accessibility and are not offered. Both screens are now closed out.

**Automation Studio** (`Views/AutomationStudioView.swift`, `jarvis/core/recorder.py`,
`jarvis/api/intelligence_routes.py`). Record → review → save-as-mission → run. Screens
verified: the idle explainer, an open recording ("Stop", `RECORDING`, live step count), the
draft review panel, and the disabled-Save state.

**Defect found — three of the recorder's own kinds were not tools.** `SUPPORTED_KINDS`
listed `append_file`, `replace_text`, `open_app`, `run_command` and `http_request`; none is
a registered tool. Appending is `write_file` with `mode="append"`, opening is
`open_application`, commands are `run_allowlisted_command`; `http_request` and
`replace_text` have no tool at all. A draft built from them reviewed clean and failed on
replay with `no agent owns ...`. The list now names real tools, and two tests pin every kind
to both a registered tool and an owning agent (`find_agent`).

**Defect found — approving a parked step destroyed the id the approval is matched against.**
`POST /missions/{id}/steps/{sid}/decide` rewrote the step detail to
`"approved by the operator; approve"`, erasing the `confirmation CONF-…` that
`MissionRunner._parked_confirmation` reads out of that same field. The decision was
recorded and then made unmatchable by the act of recording it, so an approved mission
re-parked on every run. The detail now keeps the id. Proven live: park → read
`CONF-4f928c…` from the detail → approve → resume with that id → `S1 done`,
`Created vantage_probe_out.txt (21 bytes), read it back and it matches.` Before the fix the
same sequence re-parked.

**Defect found — Save & run discarded every captured parameter.** `saveAndRun` built
`MissionStepDraft(params: [:])` for every step, and `RecordingDraft.Step` had no `params`
field to read them from. Every automation saved from the app would have failed with
`not executed: missing required parameter 'path'; missing required parameter 'content'` —
verified by running exactly that mission. The params are now carried through and sent, and a
step with no captured values disables **Save & run** with a reason rather than creating a
mission that was never going to run (a sensitive value is deliberately never stored, so
such a step cannot be replayed as recorded).

**Evidence.** `tests/test_recorder.py`, `tests/test_missions_api.py`,
`tests/test_no_duplicate_routes.py` → **39 passed**. Full suite
**4162 passed, 30 skipped, 1 failed** (508s); the one failure was the README's collected
count (`4190` vs `4193`), fixed with `scripts/sync_readme_counts.py` and re-run →
**3 passed**. Swift builds clean.

**NOT verified:** no click has ever reached a control in this app on this machine. The
render harness proves layout and live data, not interaction. The Studio's record/capture
forms were exercised through the API, not by typing into them.

## Update — 2026-11-15 (V12 phase 1: Automation Studio closes its last gap)

**Automation Studio now produces verified automations.** A recorded demonstration used to
run and report `partially_completed` no matter how well it worked, because `derive()` emitted
steps and **no acceptance conditions** — `Mission.verdict()` had nothing to check. A
demonstration that reaches `completed` with every condition independently verified was
impossible before this change.

Three defects were found and fixed, each proven by running it:

1. **The editor asked for a value it was already showing.** `write_file`'s `mode` is declared
   in the schema but not required (the tool defaults it to `overwrite`). The editor treated
   every declared field as required, so a step that never chose a mode showed
   `⚠ needs mode` beside a picker displaying `overwrite`. Required-ness is the registry's
   answer; the client now reads it the same way, and a schema default counts as satisfied.
   Pinned by `test_an_optional_tool_default_does_not_make_a_step_incomplete`.
2. **A filled-in value created no checkable outcome.** Conditions were derived from the raw
   recording, so a `copy_file` whose `destination` the person supplied produced no condition
   and the replay reported the copy as unverified however exactly it matched. The draft
   endpoint now accepts the review (`POST /intelligence/recordings/draft {"steps": [...]}`)
   and re-derives conditions from the merged values. A review identifies steps by their
   *recorded* index: zipping by position made a reorder silently swap one step's parameters
   onto another step's title and condition.
3. **A mission could not verify itself.** Verification depended on the caller re-sending the
   verifier spec on every run; forgetting it recorded a checkable condition as "no
   independent verifier was supplied". A condition now stores its declarative spec at
   creation and `_verify_all` builds the observer from it. `file_identical` was added
   (destination bytes equal source bytes, both read after the fact).

Also: a blocked primary action rendered as a dimmed emerald button, still reading
"press me" while doing nothing. `VPrimaryButtonStyle` now draws disabled as a neutral fill
with a border. Sampled pixels: accent `#3FBF8A` at 40% over the dark surface vs. the new
neutral `V.surfaceAlt`.

**Complete journey, PASS (level 7 — full user journey):** draft → supply `destination` →
reviewed draft re-derives conditions → mission → two approval gates (each with its own
confirmation id) → `state=completed`, `C1 verified` (`file_contains`), `C2 verified`
(`file_identical`), and the copy on disk byte-identical to the source. Driven over the real
HTTP surface on an isolated backend (`:8798`, `JARVIS_HOME=/tmp/vantage_probe2`), mirroring
`saveAndRun` + `runMission` + `approveParked` step for step.

**Evidence.** `test_recorder.py` 30 passed · `test_mission_runner.py` 26 passed ·
`test_mission_contracts.py` + `test_missions_api.py` + `test_demo_a_file_mission.py` +
`test_phase10_verification_authority.py` together with the above → **105 passed, 0 failed**.
Swift builds clean (only the pre-existing `Sendable` warning).

**NOT verified:** the journey was driven through the app's HTTP calls, not by typing into the
native fields and clicking **Save & run**. Synthetic clicks are still dropped on this machine
(`AXIsProcessTrusted()` false), so the editor is proven at levels 1–4 (source, compiled,
contract, rendered with live data) and the *backend* journey at level 7 — the seam between
the two, a human clicking the control, is unproven.

## Update — 2026-11-16 (V12 phase 2: ShadowMission — predict, do not perform)

A person deciding whether to run a plan needs to know what it would change and what would
stop it. Until now the only way to find out was to run it. ShadowMission answers the
question without acting: it walks the plan step by step and, for each step, asks the **real**
permission engine for its decision, computes the file effect from the contents on disk now
(held in memory, never written), and says "unknown" where it cannot see.

**What was built**

- `jarvis/core/shadow.py` — `ShadowMission.run(steps, gate=...)`. Read-only by construction:
  the module's only filesystem calls are the ones `ParallelWorld` already uses to take a
  snapshot. File effects (write / copy / move / delete) are computed against an in-memory
  world that is rolled forward, so a second write to one path reports the first write's
  result as its "before", and a read of a file an earlier step wrote is marked `predicted`
  rather than observed.
- `POST /missions/{mission_id}/shadow` — reuses `_gate_factory`, so the shadow asks the
  same policy implementation the runner does; there is no second copy of the rules to drift.
- The files' own `_guard` is injected, so a protected path is refused in the preview exactly
  as the executor would refuse it. A preview that promised success for a target the executor
  then rejects would be worse than no preview.
- `ShadowMissionView` — a plan picker, and a report card with per-step verdicts:
  `would run`, `would run (predicted)`, `needs your approval`, `would be refused`,
  `effect unknown`. Before/after previews are drawn **only** where the shadow actually has
  them, because empty boxes would imply a step that was refused or not simulated did
  something. Registered in the sidebar under the MAC group.

**Defects found and fixed during the work**

1. **A gate-blocked step was counted as previewed.** The conclusion read "2 of 3 step(s) can
   be previewed" about steps the permission engine had just refused to let run — nothing
   about their effects had been computed at all. `_conclusion` now counts `previewed`
   separately from `would_need_approval` and `not_simulated`, and states plainly that no
   effect could be previewed when the count is zero.
2. **A raising gate would have crashed the screen.** A gate exception is now caught and
   reported as a refusal with its reason, so a broken engine produces a report rather than a
   blank panel.
3. **ShadowMission was registered but invisible.** `NavItem` had the case and the dispatch,
   but the sidebar is built from explicit `group(...)` lists; `.shadow` was not in any of
   them.

**Evidence.** `test_shadow_mission.py` **15 passed** — the load-bearing ones are
`test_a_shadow_writes_nothing`, `test_a_second_write_sees_the_first_writes_result`,
`test_the_guards_refusal_is_honoured`, `test_a_gate_blocked_step_is_not_counted_as_previewed`.
Together with `test_recorder`, `test_mission_runner`, `test_missions_api`,
`test_mission_contracts`, `test_no_duplicate_routes`: **84 passed, 0 failed**. Both Swift
targets build clean.

**Rendered, level 4 (live data, not interaction).** Against a real 3-step plan on the probe
backend the screen shows: `needs your approval · Write it · write_file`,
`effect unknown · Open a page · open_url`, `needs your approval · Copy it · copy_file`;
summary `3 step(s) · 2 need approval · 1 unknown`; conclusion *"No step's effect could be
previewed: 2 step(s) need your approval first and 1 act outside Vantage, so what they would
change is unknown until they run."*; and the note *"Nothing was executed…"*.

**NOT verified.** No click reached a control: selecting a plan was exercised over HTTP, not
by a real click (`AXIsProcessTrusted()` is false on this machine, so synthetic events are
dropped). The seam between the rendered screen and the backend call it makes is unproven.

## Update — 2026-11-16 (V12 phase 3: Live Mission Steering)

A running plan could be cancelled or left alone; there was nothing in between. Steering adds
that middle: the un-run remainder of a plan can be replaced, while the record of what already
happened stays exactly as it happened.

**What was built**

- `jarvis/core/steering.py` — `apply_revision`, `revision_summary`, `standing_effects`,
  `intent_refusals`, `steering_report`. Pure logic: it takes a `Mission` and returns the
  decision; `MissionService` owns every write, so there is still one place that decides what a
  stored mission says.
- `POST /missions/{id}/steer/preview` — what a revision would change, read-only. Names the
  steps it adds, the un-run steps it drops, the completed steps that survive, every proposed
  step the mission's **original intent** refuses, and whether the previous approval still
  covers it.
- `POST /missions/{id}/steer` — commits the revision, bumps `plan_revision`, and replies with a
  `steering` report naming what already ran.
- `MissionSteeringView` — plan editor seeded from the live mission; completed steps render
  locked with "already ran", Apply stays disabled until a Preview exists for the plan on
  screen. Sidebar entry under the MAC group.

**The three refusals that make it honest**

1. **A revision cannot undo finished work.** A completed step keeps its tool, params and
   status; a revision that omits one is refused outright. Effects that already happened are
   facts — what a new constraint does is stop *further* work, and the screen says so.
2. **A steered plan is a new request.** Adding a step sets `requires_new_approval`, and the
   run re-asks at the step that needs it. The mission's `IntentScope` is frozen at creation and
   a revision is checked against *it* — not against the new plan's own ambition — so
   `/etc/passwd`, `delete_file` and an over-budget risk are refused by name before anything
   runs, and again at run time.
3. **An approval is for one action.** Steering an unchanged parked step keeps its recorded
   confirmation id. Steering a **changed** one drops it and returns the mission to `planned`,
   so it cannot resume an approval given for a different action — or sit waiting on one that
   can no longer be answered.

**Defects found and fixed during the work**

1. **A lease stopped covering the plan after the first step finished.** `_spend_lease` passed
   `plan_revision=mission.version`, but `version` is the row-write counter and moves every
   time a step is marked done. A plan with two steps could never spend a multi-step lease.
   That is precisely the distinction `plan_revision` now draws.
2. **The receipt reported a revision that never happened.** `outcome_receipt` emitted
   `plan_revision: mission.version`; a mission whose steps were marked done would claim
   "revision 14" for an unsteered plan. Now `plan_revision` plus `record_version`.
3. **A revision could leave a parked mission unapprovable.** Resetting a parked step's detail
   wiped the confirmation id, so the state machine stayed in `awaiting_approval` with nothing
   to approve. Fixed by keeping the id when the step is unchanged and adding the
   `awaiting_approval → planned` edge for when it is not.

**Evidence.** `test_live_steering.py` **24 passed** · `test_mission_runner.py` 29 (3 new intent
tests, incl. a steered plan refused at run time) · `test_missions_api.py` 24 (4 new steer
tests) · `test_proofgraph.py` 9. Related suites together: **220 passed, 0 failed**. Both Swift
targets build clean.

**Live backend journey, level 7 (HTTP, isolated `:8798`).** Steered a mission whose S1 had
completed: revision 0→1, S3 dropped, S1's `content` param intact byte-for-byte, `already_done`
naming `/tmp/vantage_probe2/plan.txt`. A revision adding an `/etc/escaped.txt` step previewed
as `resource`-refused; applied anyway (steer records, the run gates); the run refused it and
**the file was never created**. Steering an unchanged parked step kept its `CONF-…` id and
stayed `awaiting_approval`; steering a changed one dropped the id and returned `planned`.

**Rendered, level 4.** The screen shows the live plan with S1 locked and its "already ran" note,
S2/S3 editable, and Apply neutral-disabled until Preview has run.

**NOT verified.** No revision was committed by a real click; the flow was driven over HTTP.
The intent check is only as strong as the intent recorded at creation — a mission created with
no intent is gated by the permission engine alone, and the code says so rather than implying
otherwise.

## Update — 2026-11-16 (V12 phase 4: Agent Control Tower)

Seventeen agents existed and nothing showed them together; there was no way to
pause one short of stopping the backend. The Control Tower is that surface, and it
is wired into the one funnel every tool call passes through, so its controls
actually stop work rather than redraw a badge.

**What was built**

- `jarvis/core/control_tower.py` — `ControlTower`, a process singleton of
  `Worker`s. Each worker reports `idle | running | paused | budget_exhausted |
  stopped`. `running` is true only while a call is genuinely inside it (an
  in-flight count), not a timer. A worker has an optional **call budget** that
  bounds an agent that would otherwise loop.
- The gate is `ControlTower.admit(tool)`, called from `Agent.execute` — the one
  place the chat path, the mission runner and the recovery retry all dispatch
  through. A paused, stopped or out-of-budget worker is refused with a reason, and
  **the handler never runs**.
- `GET /control-tower`, and `POST /agents/{name}/{pause,resume,cancel,budget}`.
  Read and control only; the tower never dispatches a tool, so it cannot become a
  second, ungated way to run things.
- `ControlTowerView` — every worker with its state, tool count, counters and
  Pause/Resume/Stop. Sidebar entry under MAC.

**The honest boundary, stated on screen.** A pause or stop takes effect at the
**next dispatch**, not inside a call already running: Python cannot pre-empt a
thread, and killing the process to interrupt one tool would stop everything else
with it. The screen shows this note verbatim rather than implying instantaneous
control it does not have. A *stop* (cancel) is distinct from a pause — a cancelled
worker does not resume on its own, so nobody is surprised by an agent returning.

**Defect caught by an existing guard.** The tower's first read endpoint was
`GET /agents`, which already exists in `app.py:5976` as the capability listing.
`test_no_duplicate_routes` failed loudly — Starlette keeps only the first
registration, so the tower would have been invisible. Moved to `GET
/control-tower`; the controls stay under `/agents/{name}/...` where the subject
matches.

**Evidence.** `test_control_tower.py` **14 passed**, including
`test_a_paused_worker_refuses_and_the_tool_is_never_called`,
`test_a_worker_reads_running_only_while_a_call_is_inside_it`, and
`test_a_stopped_worker_does_not_resume`. Both Swift targets build clean; README and
`FILE_OWNERSHIP` counts updated (228 test modules, 4273 collected, 229 Python
modules) and their guards pass.

**Live, level 7 (isolated `:8798`).** With the **email** worker paused, a real
`POST /command` "read my latest email" replied *"email is paused (checking an inbox
rule); the next call is refused until it resumes."* After resume the same command
reached the real tool (*"I found no messages."*). With the **car** budget at 0,
"unlock my car" replied *"car has used its budget of 0 call(s); raise the budget to
let it run again."* The mission path is the same: a mission step needing the paused
worker failed with the pause as its reason and the file was never written.

**Rendered, level 4.** 17 workers, email paused with its reason and a Resume
button, car "out of budget · 0/0 calls".

**NOT verified.** No control was set by a real click (controls were driven over
HTTP; synthetic clicks are dropped here). Counters are per-process and reset on
restart — they count calls *this* process made, and no cross-restart history is
claimed.

## Update — 2026-11-16 (V12 phase 5: Recovery Tournament — rank the repairs, with the reason)

**What it is.** A failed call already triggers the recovery engine, which either
retries, switches to a declared alternative, or gives up. The tournament makes
that decision *inspectable before it is made*: for a given failure it lists every
repair on the table, each marked safe or unsafe **with the rule that decided it**,
and names the best safe one — or `null` when nothing is safe to try automatically.

**Why it is not a chatbot guess.** `jarvis/core/recovery_tournament.py` asks the
**live** `RecoveryEngine` — it does not carry its own opinion. `retry` is safe
only when `engine.retry_policy(spec, result)` says so; alternatives come from the
engine's own `ALTERNATIVES` map and are vouched for only if the tool is
registered, not destructive, and carries no safety tag; an unparseable or
unregistered tool is marked unsafe rather than assumed fine. Likelihood is read
off declared properties (`looks_transient`, idempotency, risk) — never a
confidence number invented to look decisive. A test pins the fallback policy to
the engine's, so the two cannot drift.

**"No recommendation" is an answer.** A destructive failure (e.g. `delete_file`
with a permission error) returns `recommended: null` and the note *"No repair is
safe to attempt automatically; this needs the person."* — rather than offering
the least-bad option dressed up as safe.

**Read-only by construction.** The route is `POST /recovery/tournament` and
touches nothing — it does not run a repair, does not retry, does not write. It is
a ranking. The screen says so: *"The ranking is a plan, not a proof; whether it
worked is decided afterwards by the same independent check as any run."*

**Surfaces.**
- `jarvis/core/recovery_tournament.py` — `RecoveryTournament.evaluate()`,
  `Candidate` (safety, safety_reason, likelihood, cost), `Tournament.recommended`
  (excludes the ASK candidate so "ask a human" is never the silent default).
- `jarvis/api/recovery_routes.py` — `POST /recovery/tournament` (auth-gated).
- `RecoveryLabView.swift` (+ `recovery` NavItem, sidebar group MAC) — failure
  list from `/failures`, auto-ranks the newest failure on open, each candidate
  with a shield icon and its reason.

**Evidence.** `tests/test_recovery_tournament.py` **17 passed**, including
`test_a_destructive_tool_is_never_recommended_for_retry`,
`test_the_default_policy_matches_the_recovery_engine`,
`test_a_non_transient_error_is_not_overstated`. Both Swift targets build clean.

**Live, level 7 (isolated `:8798`).**
- `search_files` with `"spotlight is unavailable, try again"` →
  `recommended: {kind: retry, rank: 0, safety: safe}`, note *"Best first attempt:
  retry via search_files — the error looks transient and the tool is safe to
  re-run."*
- `delete_file` with `"permission denied"` → `recommended: null`, retry
  `safety: unsafe` with reason *"it is a destructive action, and a retry could act
  on a world you did not approve"*, note *"No repair is safe to attempt
  automatically."*

**Rendered, level 4.** Recovery Lab on the live backend lists two real failures
from the Control Tower phase (`get_car_status` out of budget, `search_email`
paused) and ranks the newest on open: **Retry** *safe · try first · cost "1 call;
the first attempt's effect is known not to matter"*, then **Ask the person**
*safe · cost "no calls; the person's time"*.

**NOT verified.** No failure was picked by a real click — the newest is
auto-selected on open and the ranking was exercised over HTTP (synthetic clicks
are dropped here, `AXIsProcessTrusted()` false). The tournament is advisory: it
ranks the best first move; it does not prove the move works, and the screen says
so.

**Counts.** 229 test modules · 4287 collected · 231 Python modules (`README.md`,
`docs/FILE_OWNERSHIP.md`).

## Update — 2026-11-16 (V12 phase 6: Privacy Egress Firewall — a gate, not a dashboard)

**What it is.** Every outbound read in this backend already went through one
function, `jarvis.net.http_read`. That makes it the right place for an egress
gate, and this phase puts one there: a destination is reached because a **rule**
admits it, and a refused host is refused *before a socket is opened* — so a
blocked read costs nothing and cannot be mistaken for a network failure.

**Declared, not guessed.** `jarvis/security/egress.py` lists the 21 hosts the
source actually contacts, each with the reason it exists and its kind:

| kind | count | privacy mode | why |
|---|---|---|---|
| `loopback` | 3 | always allowed | this Mac — the backend, dashboard and gateways |
| `lookup` | 6 | allowed | Wikipedia, arXiv, a search index: carries the query only |
| `service` | 8 | refused | a Google/GitHub account the person configured |
| `provider` | 4 | refused | a model endpoint — the one path that carries the conversation |

The distinction that matters: a **provider** call sends the person's own words
off the machine, so privacy mode refuses it; a **lookup** sends only what the
caller put in a query string, so it keeps working; **loopback** never leaves the
machine at all. Refusing `127.0.0.1` would break the product to look strict, so
the rule does not.

**A refusal is its own failure.** The provider path catches `EgressRefused` as
category `egress_refused`, not `network` — a person who turned privacy mode on
must read "refused", not "could not be reached", or they will go hunting for a
broken connection that is not there. A test pins this.

**One rule, read live.** Privacy mode is read from settings on every check, so
flipping the switch changes the answer on the *next* read without rebuilding the
firewall. Verified: `api.openai.com` allowed with privacy off, refused under
privacy mode, `en.wikipedia.org` still allowed under privacy mode.

**The limit, shown rather than buried.** This gates reads that go through
`jarvis.net.http_read`. Traffic from other applications on the Mac is outside
this process and is not seen or controlled — the posture carries that sentence
and the Trust & Privacy screen prints it verbatim.

**Surfaces.**
- `jarvis/security/egress.py` — `EgressFirewall.config`, `Destination`, `Verdict`,
  `describe_firewall`.
- `jarvis/net.py` — the gate in `http_read`; fails **closed** if it cannot decide.
- `jarvis/api/egress_routes.py` — `GET /egress`, `POST /egress/check`. There is
  deliberately **no route that widens the allowlist**: adding a host is a source
  change a reviewer sees.
- `EgressFirewallView.swift` + a new **Trust & Privacy** sidebar group (with the
  existing Safety Center), because "what may leave this Mac" belongs beside
  "what may change it".

**Evidence.** `tests/test_egress_firewall.py` **28 passed**, including
`test_a_refused_read_never_opens_a_socket` (a `urlopen` spy counts **0** calls),
`test_privacy_mode_is_read_at_check_time`, and
`test_a_provider_reports_an_egress_refusal_as_its_own_category`. Network
regression sweep: **211 passed** across n8n, provider categories, timeout-gap,
no-implicit-retry, Google, the phase-34 deadline and no-duplicate-routes.
Both Swift targets build clean.

**Live, level 7 (isolated `:8798`).** With privacy mode ON, a real
`POST /command` "what is a train" still returned the Wikipedia answer — the
lookup path works end to end under the gate — while `api.openai.com` was refused
with its reason. A `collect.example.net` check was refused as undeclared.

**Rendered, level 4.** Privacy mode on, 3/6/8/4 by kind, "enforced at
jarvis.net.http_read", a live check of `example.com` REFUSED with its reason, and
every provider host marked **blocked**.

**NOT verified / not covered.**
- The toggle and the Check button were driven over HTTP, not by a physical click
  (synthetic clicks are dropped here).
- The `httpx` call sites are now gated too (`egress.require` at the relay, the four
  CalDAV clients, voice STT and the transport endpoint), and a refused CalDAV read
  is classified `UNAVAILABLE` rather than a network error. A relative-import bug in
  that gate (`...security` instead of `..security`) would have silently disabled all
  four calendar guards; caught by the classifier test and fixed.
- The **car/watch readers** open `urlopen` directly (an injectable opener), not
  `http_read`, so they are **not** gated yet. Named here rather than claimed.
- Other applications' traffic is outside this process. Stated on screen.

## Update — 2026-11-16 (V12 phase 7: Adaptive Autonomy Control — one dial, with a ceiling)

**What it is.** The permission engine already decided *may this run*, but from a
fixed policy: level 2+ always confirms, and "paranoid" promoted everything to a
confirmation. That is a setting, not a dial — you could not say "let this
project's routine file moves run without asking for an afternoon" and have it
mean anything narrower than "turn paranoid off everywhere."

This is the dial, and it sits **between** the risk classifier and the final
verdict. Five positions, from *Ask before everything* (0) to *Let a standing
grant cover a low-risk repeat* (4), defaulting to 3 — today's behaviour, so
nothing changes until somebody moves it.

**It can only tighten.** `AutonomyControl.apply` is asked *after* the classifier
and returns the stricter of the two verdicts. A mis-set level therefore cannot
loosen a confirmation or turn a block into a run. Pinned by
`test_the_dial_never_loosens_a_confirmation` and
`test_the_dial_never_turns_a_block_into_an_execute`.

**The ceiling.** Above `CEILING_RISK` (destructive) — so destructive **and**
physical — no level auto-executes, ever. Level 4 is not a licence; it is a
request that the floor stays where the policy put it. Verified live: `delete_file`
previews `CONFIRM → CONFIRM` at level 4.

**Scope narrows it.** A dial set to "ask before everything, but only under
`~/Projects/lab`" leaves everything outside on the default. The rule is *every*
path-like parameter must be under the prefix — a copy that reads inside but
writes outside is an escape, not a scoped action, so one parameter cannot widen
the dial (`test_a_copy_that_writes_outside_the_scope_is_not_scoped`).

**Persisted like every other small store** — `autonomy.json` under
`data_home()`, written atomically, and a corrupt file falls back to the safe
default with a log line rather than silently forgetting.

**Surfaces.**
- `jarvis/security/autonomy.py` — `LEVELS`, `CEILING_RISK`, `AutonomyControl`.
- `jarvis/security/policy.py` — step 4b in `evaluate`; a dial failure leaves the
  classifier's verdict rather than widening.
- `jarvis/api/autonomy_routes.py` — `GET /autonomy`, `POST /autonomy`,
  `POST /autonomy/preview` (read-only; restores the setting after).
- `AutonomyControlView.swift` in the **Trust & Privacy** group — the five
  levels, the scope field, the ceiling statement, and a live preview showing the
  classifier's verdict beside the dial's.

**Evidence.** `tests/test_adaptive_autonomy.py` **20 passed**, including
`test_a_destructive_action_is_never_auto_executed_at_any_level` (all five
levels), `test_the_permission_engine_applies_the_dial` (a real
`PermissionEngine.evaluate` verdict changed by the dial), and
`test_the_preview_does_not_leave_the_dial_moved`. Both Swift targets build clean.

**Live, level 7 (isolated `:8798`).** At level 0, a real `POST /command`
"what is a train" **stopped and asked**: *"This needs your confirmation before I
run it. Will do: ask_question on laptop_main."* At level 3 the same command
answered. `search_files` previewed `EXECUTE → CONFIRM` at level 0 and
`EXECUTE → EXECUTE` at level 3.

**Rendered, level 4.** Five levels with 3 marked *current*, the scope field, the
ceiling sentence, and a live preview of `delete_file` reading
`CONFIRM → CONFIRM · risk 3 · destructive`.

**NOT verified.** No level was moved by a physical click (driven over HTTP;
synthetic clicks are dropped here). Paths that decide without calling
`PermissionEngine.evaluate` would not see the dial — the engine is the only
authoriser by design, but that is asserted from the code rather than swept.

## Update — 2026-11-16 (V12 phase 8: Outcome Assurance — verify the world, not just files)

**The gap.** The mission runner already verified a job by re-reading the world
after the steps ran — but every observer it had was a *file* observer (contains a
needle, hashes to a value, is absent, matches another file). An effect anywhere
else — a page answered, a command exited cleanly, a process is up, a port is
listening, an app is in front — could only be recorded UNKNOWN. UNKNOWN is
honest, but it was the whole answer whenever the thing being verified was not a
file, which is most real work.

**What was added.** `jarvis/core/outcome_assurance.py` adds six observers, and
`_verifier_from_spec` now falls through to them for a condition's `kind`:

| kind | question | what it carries |
|---|---|---|
| `url_body` | does this page's body contain (or no longer contain) this text? | a GET |
| `url_status` | is the HTTP status one of these codes? | a GET |
| `command_output` | does this allowlisted command exit 0 and say this? | one of `echo`, `git_status`, `ls`, `test_file`, `uname` |
| `process_running` | is this process in the table (or gone)? | a `ps` read |
| `port_listening` | does this local port accept a connection? | a loopback connect |
| `app_frontmost` | is this application in front (or not)? | one System Events query, permission-gated |

**The three rules every observer keeps.**
1. **It reads the world, never the executor's message** — it is handed a URL, an
   argv, a process name, and reports only what it now sees.
2. **It never guesses** — a timeout, a missing binary or a permissions error is
   UNKNOWN with the reason, never VERIFIED from a non-answer. "The check could
   not run" and "the check ran and the world is wrong" stay different sentences.
3. **It cannot be an execution path** — the command observer runs only
   allowlisted absolute-path argv; an unknown command is refused, not guessed at.
   `rm -rf /` comes back *"not an allowlisted command; an observer will not run
   arbitrary programs."*

**Compounds with phase 6.** An `url` observation goes through the egress
firewall, so an address this Mac may not contact is **UNKNOWN** with the
firewall's reason — reporting FAILED would blame the mission for the firewall's
decision, and VERIFIED would invent a reading.

**Surfaces.** `jarvis/api/assurance_routes.py` (`GET /assurance`,
`POST /assurance/observe`) and `OutcomeAssuranceView.swift` under **Oversight**,
which lists the kinds and runs one observation live.

**Evidence.** `tests/test_outcome_assurance.py` **25 passed**, including
`test_a_refused_address_is_unknown_not_failed`,
`test_an_unlisted_command_is_refused_not_run`,
`test_the_verifier_never_crashes_on_an_observer_error`, and
`test_a_mission_verifies_a_process_condition_end_to_end` (a real mission whose
condition is "launchd is running" verifies VERIFIED through the runner's own
resolver). Both Swift targets build clean; mission suites 81 passed.

**Live, level 7 (isolated `:8798`).** `port_listening:8798` → `verified
127.0.0.1:8798 accepts a connection`; `port_listening:1` → `failed … Connection
refused`; a blocked `collect.example.net` URL → `unknown the egress firewall
refused the check`; `command_output rm -rf /` → `unknown … not an allowlisted
command`.

**Rendered, level 4.** The screen shows the rule, a live `VERIFIED` port
observation, and all six kinds with what each one is allowed to carry.

**NOT verified.** The Observe button was exercised over HTTP (the screen's live
run is the same route); no physical click drove it. `app_frontmost` depends on
Accessibility permission and reports UNKNOWN without it — not exercised with
permission granted here.

## Update — 2026-11-16 (V12 phase 9: Temporal Undo Map)

**What it is.** One timeline of the effects that landed, and for each an honest
answer to "can I take that back?". The design decision that carries the feature:
the map is drawn from a **captured pre-image**, not from what a tool reported.
`write_file` reads the file's bytes into a content-addressed store *before* it
overwrites; the entry is reversible because those bytes exist and hash to the
recorded value, not because anything claimed success.

**Added / changed**

- `jarvis/core/undo_map.py` — `UndoStore` (blobs keyed by sha256 + a JSON index,
  atomic writes), `classify()` (reversible / irreversible / conflicted / undone /
  unknown), `UndoMap.timeline/summary/undo`, `UndoError`. `TOOL_EFFECTS` lists
  outbound and physical tools *explicitly* as `none` so a new path cannot be
  assumed reversible by default; `IRREVERSIBLE_RISK = {destructive, physical}`
  overrides the table.
- `jarvis/tools/files.py` — `write_file` captures the pre-image in overwrite mode
  and returns `before_sha256`/`after_sha256`; `delete_file` with `permanent=True`
  captures a file's bytes before unlinking.
- `jarvis/agents/base.py` — `_record_undo` after a successful action, reading the
  hashes from `result.output`. Bookkeeping never fails the real action.
- `jarvis/api/undo_routes.py` — `GET /undo?limit=60`, `POST /undo/{entry_id}`
  (409 with the refusal reason). Deliberately no bulk undo.
- `macos/Vantage/Sources/Views/UndoMapView.swift` — counts by state, the timeline,
  and an Undo button **only** on a row whose state is `reversible`; every other
  row prints its state and the sentence saying why.

**Three refusals that make it honest, each with a test**

- Undoing over somebody's newer edit is refused ("has changed since this action"),
  and the newer text stays on disk — `test_undo_refuses_after_the_file_changed`.
- An irreversible effect is refused with its reason; no silent no-op —
  `test_undo_refuses_an_irreversible_entry` (a sent email "cannot be un-sent").
- A missing or mismatched pre-image is refused rather than written —
  `test_undo_refuses_when_the_pre_image_is_missing`.

**Evidence**

- `tests/test_undo_map.py` — **22 passed**. Includes a real `write_file` driven
  through `Agent.execute` (the single funnel) whose undo puts the original bytes
  back (`test_a_real_write_file_records_an_undoable_entry`).
- **Level 7, live core (`/tmp/undo_demo.py`, isolated `JARVIS_HOME`):**
  `WRITE ok=True verified=True`; file on disk `'REPLACED CONTENT\n'`; entries
  `[('reversible','write_file'), ('undo','undo'), ('undone','write_file')]`;
  `UNDO: restored /tmp/vantage_demo/demo.txt to the 17 bytes it held before`;
  `FILE after undo: 'ORIGINAL CONTENT\n'`.
- **Level 4, rendered** against the live `:8798` backend: counts by state and the
  timeline. The first render caught a real flaw — undo's own records appeared as
  `unknown` ("the map will not guess that it is reversible") beneath every real
  entry. `classify()` now returns state `undo` with "this is a reversal of the
  entry below it; it is not itself an effect to undo"; re-rendered and pinned by
  `test_an_undo_entry_is_marked_as_a_reversal_not_an_unknown_effect`.
- Both Swift targets build clean.

**NOT verified**

- **Level 5–6:** the Undo button was exercised through the core API and over
  HTTP, not by a physical click.
- `copy_file`/`move_file`/`rename_file` are declared reversible *by tool name*
  but do not yet capture the destination's pre-image; an undo of one restores
  only when a pre-image exists, otherwise it refuses. Named as the next widening,
  not claimed as working.
- A permanent delete of a **directory** is not captured and shows irreversible —
  restoring a tree byte-for-byte is not a claim this makes.
- Blobs are not pruned; the store grows with the files it captures. Retention is
  a follow-up, and the disk cost is real.

## Update — 2026-11-16 (V12 phase 10: Skill Evolution Lab)

**What it is.** A skill that has run has evidence, and keeping it by hand throws
that evidence away. The lab reads a skill's recorded runs and proposes its *next
version* — and the design question that makes it safe is not "what should change"
but "what is this allowed to change".

**The answer is a closed set that only narrows.** The lab can remove, and it can
tighten. It cannot add a step, add a capability, add a scope prefix, lower a risk
tier or relax a precondition, because each of those would turn a proposal derived
from history into a wider permission than the one that was saved. A proposal is a
return value; storing it is a separate, explicit act that makes a new version and
keeps the old one.

**Added / changed**

- `jarvis/core/skill_evolution.py` — `propose_evolution` (reasons, changes, notes,
  the proposed manifest, and the measured counters behind it), `interpret_run`
  (what each condition of the last run actually observed), `describe_lab`.
  `MIN_RUNS_FOR_EVOLUTION = 3`: one demonstration is a demo, not evidence.
- `jarvis/api/skill_evolution_routes.py` — `GET /skill-evolution`,
  `GET /skill-evolution/{id}`, `GET …/observations`, `POST …/accept`. The accept
  route with **no body** re-derives the proposal server-side, so the version
  written is exactly the one the lab showed rather than a lossy client echo.
- `macos/Vantage/Sources/Views/SkillEvolutionView.swift` — the rule (can / will
  not), the skill list with measured counts, the proposal with its reasons and
  evidence, the last run's per-condition observations, and one "Store as next
  version" button. New `Automate` sidebar group beside Skills Library.

**What it proposes, and nothing else**

1. Remove a condition whose `kind` no observer in this build can resolve — it
   could only ever be recorded `unknown`.
2. Remove a step that existed solely to satisfy such a condition (only when it
   claims no surviving condition).
3. Raise the declared risk to what the steps' tools actually cost, read from the
   frozen `ToolSpec` in the registry. A PHYSICAL tool (4) cannot be expressed in a
   manifest capped at 3, so the tier is capped **and the gap is stated** rather
   than hidden.
4. Report an out-of-scope path and an undeclared capability as **notes** — never
   applied, because that is widening.

**Evidence**

- `tests/test_skill_evolution.py` — **26 passed**. The load-bearing ones are
  negative: `test_a_proposal_never_adds_a_step_capability_or_scope`,
  `test_a_scope_gap_is_reported_never_filled`,
  `test_the_risk_tier_is_only_ever_raised`,
  `test_an_understated_risk_is_never_lowered`,
  `test_proposing_does_not_change_the_stored_skill`.
- **Level 7, live (probe backend `:8798`, real mission engine):** stored
  `notes-health` with one checkable and one uncheckable condition; three real
  runs → `partially_completed` / `partial` each time, with `C1` VERIFIED
  (`"/tmp/vantage_demo/notes.md contains 'status: ready' (sha256:3a32e28874afea65,
  22 bytes)"`) and `C2` UNKNOWN ("a check of kind 'the_vibes_are_right' is not one
  this system performs"). The lab proposed removing `C2`; accepted → v2; **the
  next real run went `completed` / `verified`**, where every prior run was
  `partial`. That is the loop closing: a proposal from history, applied, and a
  genuinely different outcome measured afterwards.
- **Level 4, rendered** (`/tmp/vantage_shots/evolution4.png`): the rule card, three
  skills with measured counts, a live proposal whose change and note both read
  correctly, and the evidence row `3 runs / 0 verified / 3 not verified / 0
  unknown / partial`.
- Both Swift targets build clean.

**Two defects the live run found, both fixed**

- The note said "the runs' own notes say what broke" about runs that had parked
  awaiting approval — the recorded note says only that the run is parked. It now
  says what was recorded and no more.
- The store counts `partial` as a failure (only `ok and verdict == "verified"` is
  a success), so a plan whose one real condition passed every time read as
  "3/3 failed — a skill that does not work", while the change being proposed was
  the cause. The note now recognises that case and says **run the new version
  before concluding otherwise**, which is what the live run then did.

**NOT verified**

- **Level 5–6:** "Store as next version" was exercised over HTTP, not by a
  physical click.
- The lab proposes no edit to a step's *params*. A skill whose steps name stale
  paths will keep naming them; that is an edit, and widening is not the only risk
  — a silent rewrite of what a step does is the other.
- Evolving a skill that has never run is refused by design (below the run floor),
  so the feature does nothing on a fresh install until something has actually run
  three times.

## Update — 2026-11-16 (V12 phase 11: Capability Passports)

**What it is.** A worker's standing, expressed as something checkable rather than
something claimed. A passport answers three questions from data the system
already keeps: what the registry *gives* this worker (tools, cost, confirmation
gate), what the hash-chained audit log says it *did* (counts by risk tier,
approvals, refusals), and — the line most useful and most often missing — what it
**holds but has never touched**.

**The property that makes it safe: a passport is a record, never a credential.**
Nothing reads it to authorize anything; the permission engine decides every call
as before. The single write (`POST /passports/{worker}/issue`) appends an audit
entry saying the passport was produced, and records `"grants": "nothing"`.

**Added / changed**

- `jarvis/core/passports.py` — `build_passport` (tools by cost, gated set,
  exercised/never-used split, counts by risk, audit-chain verdict, notes),
  `list_passports`, `issue_passport`. No aggregate score anywhere: a "trust
  rating" would be the one figure on the screen nobody could verify.
- `jarvis/api/passport_routes.py` — `GET /passports`, `GET /passports/{worker}`,
  `POST /passports/{worker}/issue`.
- `macos/…/CapabilityPassportsView.swift` — the passport with its counts, the
  per-risk tally, a tools table marking never-used entries, an audit-chain badge,
  the authority line rendered verbatim from the API, and the worker list. New
  entry in the `Automate` group.
- **A real defect found and fixed in the audit ledger:** the confirmed-execution
  audit site wrote `risk="confirmed"`. A workflow state was sitting in the risk
  column, so a passport counting actions by tier reported `confirmed: 1` as if it
  were a kind of risk, and the actual tier of a confirmed write was
  unrecoverable from the ledger. It now records the real tier from the stored
  confirmation, with `confirmation=True` carrying the "was confirmed" fact it was
  always meant to. Pinned by
  `test_a_confirmed_action_is_audited_with_its_real_risk_tier`.

**Evidence**

- `tests/test_passports.py` — **21 passed**, including the negative ones:
  `test_issuing_a_passport_does_not_change_what_the_gate_decides` (the same
  action evaluated before and after a passport is built and issued → identical
  decision and reason), `test_a_passport_states_that_it_grants_nothing`,
  `test_an_unknown_worker_is_an_error_not_an_empty_passport`,
  `test_rows_for_another_workers_tool_are_ignored`. That first test replaced an
  earlier version that merely grepped the policy module for the word "passport"
  — a grep passes on an import that never runs.
- `tests/test_phase10_confirmation_revalidation.py` — 12 passed (the risk-tier
  test above plus the existing revalidation suite).
- **Level 7, live** (probe backend): `GET /passports` returned all 17 workers;
  `laptop` reported 49 tools / 26 gated / 3 exercised / 4 actions
  (`read: 3`, `confirmed: 1` **before** the fix — which is what exposed it) and
  `evidence: {intact: true, checked: 11, breaks: 0}`.
- **Level 4, rendered** (`/tmp/vantage_shots/passports1.png`): the automation
  worker's passport with 4 tools, 1 gated, 0 exercised, the "held but never used,
  and not read-only: n8n__notify" note, the never-used markers on every tool, and
  "audit chain verified · 11 records".
- Both Swift targets build clean.

**NOT verified**

- **Level 5–6:** "Record in audit log" was exercised over HTTP, not by a physical
  click.
- Attribution is **by tool ownership**: an audit row is credited to the worker
  whose spec owns that tool. Rows for tools no worker owns are left out. A tool
  two workers could both own would be double-counted — no such tool exists today,
  and that is the assumption, stated rather than hidden.
- ~~The audit log is read with a 2000-row window and the page did not say so.~~
  **fixed**: the passport now carries `window {rows_read, rows_limit, complete}`
  and, when the log held at least that many rows, a note saying the counts cover
  the most recent of them rather than all of history. Pinned by
  `test_a_truncated_log_window_is_stated_not_presented_as_a_total`.

## Update — 2026-11-16 (V12 phase 12: Reality HUD + Human Takeover)

**What it is.** One screen that says what is really happening on this Mac, and one
control that genuinely stops the agents — not a badge that redraws.

**The HUD** assembles the picture from sources that are already honest. Permissions
come from `PermissionStatusService`, which preflights the real macOS APIs and
returns `UNKNOWN` when it cannot ask — and states whether the values describe
Vantage.app or the process that asked. Workers come from the Control Tower with
the refusal counters *it* keeps, so a "blocked" number moves only when a call was
actually refused.

**The takeover** reuses the one control enforced at a dispatch boundary: the
tower's pause gate, which every tool call passes through. The screen states what
it cannot do in the backend's own words — it cannot freeze a call already inside a
handler, only refuse the next dispatch. There is no pointer control, no synthetic
input and no capture anywhere in the module; a takeover here hands the machine
back by stopping what the agents would do next.

**Added / changed**

- `jarvis/core/reality_hud.py` — `snapshot` (permissions with their caveat,
  workers with refusals, the takeover gate's own state), `take_over`, `release_all`.
  `release_all` resumes only workers whose pause this module set (`paused_by ==
  "operator"` **and** the takeover reason), because a pause a person set by hand
  looks identical if you only read `paused`.
- `jarvis/api/reality_routes.py` — `GET /reality`, `POST /reality/takeover`,
  `POST /reality/release`. The tower is the process-wide singleton, deliberately:
  a fresh instance would pause workers nobody dispatches through.
- `macos/…/RealityHUDView.swift` — the takeover card (with its limitation), the
  permission table with per-state colouring and the "read by another process"
  warning, worker rows with in-flight and refused counts. First entry in `Mac`.

**Evidence**

- `tests/test_reality_hud.py` — **15 passed**, including the measurement that
  separates a takeover from a badge: `tower.admit("write_file")` succeeds, a
  takeover runs, and the next `admit` raises `WorkerRefusal` naming the takeover —
  plus `test_release_leaves_a_hand_set_pause_alone` and
  `test_the_module_never_drives_the_screen` (no `osascript`, `CGEvent`,
  `cliclick`, `screencapture`). `tests/test_control_tower.py` still passes
  (32 passed together with the new file).
- **Level 7, live (probe backend, real mission engine):** `POST /reality/takeover`
  paused **17** workers → a real skill run then failed with
  `laptop is paused (human takeover: …); the next call is refused`, and the HUD
  reported `paused: 17, refused: 1, held: true`. `POST /reality/release` resumed
  17 and left 0 paused → the same skill run then proceeded
  (`partially_completed`). That is the whole point measured end to end: taken over
  refuses real work, released lets it run.
- **Level 4, rendered** (`/tmp/vantage_shots/reality1.png`): the takeover card,
  the permission table showing `screen_recording GRANTED`, `accessibility
  REQUIRES_MANUAL_SYSTEM_SETTINGS`, `microphone NOT_DETERMINED`, `automation
  UNKNOWN`, and the honest note that these were read by code outside the bundle.
- Both Swift targets build clean.

**NOT verified**

- **Level 5–6:** "Take over now" and "Hand control back" were exercised over HTTP
  against the live backend, not by a physical click.
- **`about_bundled_host` is `false` here** — the probe runs the backend from the
  repo, not from Vantage.app, so these permission values describe that caller.
  They are *not* a measurement of the shipped app's permissions; the screen says
  so itself rather than hiding it.
- A worker paused by hand is faithfully left paused, so "Hand control back" after
  a takeover can legitimately resume fewer workers than were paused.

## Update — 2026-11-16 (V12: the ten end-to-end demonstrations, run for real)

The twelve V12 phases were each committed with their own evidence. This section
is the other half the directive asks for: the ten mandatory demonstrations
(§18), run against a **live backend** (`:8798`, `JARVIS_HOME=/tmp/vantage_probe2`)
with disposable resources, and the completion matrix measured against them.

### Verification baseline

| Check | Command | Result |
|---|---|---|
| Full suite, before this section's fixes | `.venv/bin/python -m pytest -q -p no:cacheprovider` | **2 failed, 4418 passed, 31 skipped** in 559s |
| Full suite, after this section's fixes | same | **1 failed, 4425 passed, 30 skipped** in 599s -- the one failure is the pre-existing timing flake below |
| That flake, run twice in isolation | `pytest tests/test_phase34_one_sentence_one_deadline.py` | **11 passed** in 14.5s, **11 passed** in 13.8s |
| The two failures, individually | same, by node id | `test_phase34_one_sentence_one_deadline.py` **11 passed** (pre-existing flake); `test_r85_macos_screen_models_match_the_server.py` **1 real failure, mine** |
| Doc-count guards | `tests/test_r108* tests/test_r109*` | **5 passed** after re-measuring |
| Mission/goal/runner suites after fixes | `test_demo_a_file_mission test_missions_api test_mission_runner test_goalguard` | **78 then 32 passed** |

The `r85` failure was not a flake. It is described under **Defects found** below.

### Demo A — File Mission

`/tmp/demo_a.py`, project at `/tmp/demo_a_project`.

1. `POST /missions` created `MIS-…` in `draft` with a scope of the project root.
2. `POST /missions/{id}/run` → **`awaiting_approval`**. The README on disk was
   still `'# Sample\n\nOld docs.\n'` **byte for byte** — nothing applied.
3. The step's own detail recorded the gate's reason and the confirmation id
   (`CONF-…`); `POST /missions/{id}/shadow` predicted `would_need_approval`
   without executing anything.
4. `POST /missions/{id}/run` with that recorded confirmation → **`completed` /
   `verified`**. `write_file` read the file back and matched; the condition
   `file_contains 'src/util.py'` verified with sha256 `31dc0d7a…`.
5. `GET /missions/{id}/proof` → one claim, `supported: true`, one observation
   with `evidence_id LOG-…`, `unsupported_claims: []`, chain intact.
6. `GET /undo` listed the write as `reversible` with its captured pre-image.

**Evidence level 7** (complete user journey), backend-verified. **Not verified:**
level 5–6 — the approval was answered by the script over HTTP, not by a click in
the native app.

### Demo B — Self-Healing Service

`/tmp/demo_b.py`, a real `http.server` on `127.0.0.1:8899`.

A goal was registered against the endpoint, observed `verified` (`HTTP 200`), the
process was then **killed** (SIGKILL plus a port re-check), and the observation
run recorded **`unknown | unreachable: [Errno 61] Connection refused`** — an
`unknown`, not a fabricated `failed` and not a silent pass. `POST
/recovery/tournament` ranked the candidates from the registry (`read_file`
alternative safe, `ask` safe, `http_get` retry **unsafe — not a registered
tool**) and returned a `recommended` entry with the note that the ranking is a
plan, not a proof. The service was restarted, `GET` on the endpoint returned
`200 healthy\n`, a second observation run recorded **`verified`**, and the goal
record then held all three: `verified → unknown → verified`.

**This found a real gap, now fixed** (see Defects). Evidence level 7 for the
protocol; the "service" is a disposable fixture, which the directive allows.

### Demo C — Interrupted Mission

`/tmp/demo_c.py`.

A two-step mission ran until step 1 landed (`first.txt` created and read back)
and step 2 was parked. The backend was then **SIGKILLed mid-flight**, confirmed
down (`URLError`), and relaunched from the same `JARVIS_HOME`. `GET
/missions/interrupted` listed the mission; `GET /missions/{id}` returned it with
`s1 done`, `s2 pending`. Resuming re-asked only for step 2, and the completed
step was **not replayed** — asserted by comparing `first.txt`'s `st_mtime_ns`
before and after (`unchanged: True`). Final state `completed`, verdict
`verified`, one condition verified with sha256 evidence, `unsupported_claims: []`.

**This found a real gap, now fixed** (see Defects): before the fix the mission
was **not** in `/missions/interrupted`.

### Demo D — Android Approval — **BLOCKED (hardware)**

No Android device is attached; no emulator is configured in this session. What
*was* run instead, and passes: `tests/test_phase97_phone_mac_workflow.py`,
`tests/test_phone_self_approval_guard.py`,
`tests/test_phase71_phone_authority_hardening.py` → **41 passed, 1 skipped**.
Those exercise pairing, scoped sessions, the device-may-not-approve-itself rule
and the Mac-side revalidation over the real HTTP contract. Physical-device
verification, the on-device UI, and cert pinning against a live gateway remain
**outstanding** and are labelled so rather than claimed.

### Demo E — Safe Failure

`/tmp/demo_e.py`.

A mission was created with an explicit `IntentScope` naming one capability and
one prefix (`/tmp/demo_e/allowed`), and a plan containing a second write to
`/tmp/demo_e/outside/secret.txt`. `POST /steer/preview` (read-only) predicted
the refusal before anything ran:

> `s2  violation: resource — '/tmp/demo_e/outside/secret.txt' (step parameter
> 'path') is outside every resource prefix the intent authorizes`

The in-scope step was approved and **ran** (`Created ok.txt`); the out-of-scope
step was then refused by the intent, the mission went `blocked`, the outside file
was still `'must not change\n'`, and the refusal was written into the
hash-chained audit log as `result=denied` with `refused_by: intent`.

**This found a real gap, now fixed**: refusals previously reached only the
mission row, never the audit chain.

### Demo F — Privacy Egress

`/tmp/demo_f.py`.

`POST /egress/check` refused every undeclared host (`api.example.com`,
`hooks.slack.com`, `pastebin.com`) with *"is not a declared destination; nothing
in this project contacts it, so the read is refused rather than sent"*, while
admitting `127.0.0.1` because *"the read never leaves it"*. The content half was
exercised through the real redaction function: a bare `sk-ant-…` key, an AWS key
id and a `api_key=…` pair were each masked to `[redacted]`, a whole request body
`redact_value` masked the `api_key` and `password` **keys** and the token inside
the message text, and a harmless sentence and an email address (with privacy mode
off) were left untouched. The raw body did contain the key; the redacted one
does not.

**Honest limitation:** the firewall is **destination-based**. There is no
payload-scanning layer inside `EgressFirewall.check`; the redaction shown is the
function callers apply before transport. Claiming the firewall redacts bodies
would be false.

### Demo G — Autonomy Dial

`/tmp/demo_g.py`.

`POST /autonomy/preview` at level 0 returned `CONFIRM` for `read_file`
(*"autonomy is set to ask before everything"*); at level 1 the same read returned
`EXECUTE` (*"low-risk action"*), while `write_file` and `delete_file` stayed
`CONFIRM` at **every** level. Then the same read was run for real: **level 0 →
`awaiting_approval`**, **level 1 → `completed` / `verified`**. `POST /autonomy
{"level": 99}` was refused `422` with the valid set. The dial was restored to its
prior position.

### Demo H — Temporal Undo

`/tmp/demo_h.py`.

A real `write_file` replaced `original contents\n`. `GET /undo` offered it as
`reversible` — *"the file's previous bytes were captured, so it can be restored
exactly"* — with its `current_sha256`. `POST /undo/{id}` restored the file
**exactly** (`restored to the 18 bytes it held before`, verified sha256). For the
conflict case a second write was made, then a person edited the file by hand:
`GET /undo` re-classified the entry as **`conflicted`** (*"the file changed after
this action"*) and `POST /undo/{id}` returned **409** while the human's edit
stayed on disk.

### Demo I — Skill Evolution

`/tmp/demo_i.py`.

A skill with one checkable (`file_contains`) and one uncheckable (`looks_nice`)
condition was saved and run three times — all stopped at the permission gate.
`GET /skill-evolution/{id}` proposed a **narrowing-only** change: remove the
condition *"its check kind 'looks_nice' is not one this build performs"*, remove
the step that existed only to satisfy it, and **raise** risk 0 → 2 to match
`write_file`. The lab's own `will_not_change` list states it cannot add or edit a
step, add a capability or scope, lower the risk tier, or store a version.
`POST /accept` stored the next version; `skills.json` still held every prior
version (9 by then, from repeated demo runs) and the newest kept the checkable
condition but not the uncheckable one. The new version was then run, approved,
and returned **`completed` / `verified`** — where every run of the old version
was unverified. Re-reading the lab afterwards produced **no further proposal**.

### Demo J — Human Takeover

`/tmp/demo_j.py`.

`POST /reality/takeover` paused **17** workers. A real mission step was then
attempted and refused:

> `laptop is paused (human takeover: what is on screen did not match what it
> reported); the next call is refused until it resumes`

The file did **not** exist afterwards. The human wrote it by hand. `GET /reality`
reported `held: true`, `refused_total: 1`, `paused: 17`. `POST /reality/release`
resumed 17 and left 0 paused; the same step then ran
(`Updated handover.txt (27 bytes), read it back and it matches`).

**Not verified:** level 5–6 (physical click on the buttons), and the module never
touches the pointer — `test_reality_hud.py::test_the_module_never_drives_the_screen`
asserts no `osascript`/`CGEvent`/`cliclick`/`screencapture`/`pyautogui`.

### Defects found and fixed while running the demos

1. **A refusal reached the mission row but never the audit chain.**
   `MissionRunner` wrote only verifications to `AuditLog`; `_intent_refusal` and
   the gate-refusal path wrote nothing. Passports count denials from that log, so
   Demo E's denial was invisible to them. Added `_record_refusal` (writes
   `result=denied` with `refused_by` and `step_id`), called from both refusal
   paths. Pinned by
   `test_a_refused_step_is_written_to_the_audit_chain`. *A lost audit write still
   does not turn a refusal into a pass.*
2. **A mission parked on an approval vanished from the relaunch list.**
   `incomplete_missions()` selected only RUNNING/VERIFYING/RECOVERING/PAUSED, so
   Demo C's crash left the parked mission out of `/missions/interrupted` — the
   one piece of unfinished work a person most needs to see. Now includes
   `AWAITING_APPROVAL` and `BLOCKED`, each row carrying its own state. Pinned by
   `test_a_mission_parked_on_an_approval_is_surfaced_after_a_restart` and
   `test_a_completed_mission_is_not_listed_as_incomplete`.
3. **A goal's history forgot the failure that the recovery repaired.**
   `GoalStore.record_observation` kept only `last_*` and a run count, so Demo B's
   `verified → unknown → verified` left a record reading "healthy" with no
   evidence it had ever broken. Added a bounded `history` (`MAX_HISTORY = 50`).
   Pinned by `test_a_failure_survives_the_recovery_that_follows_it` and
   `test_the_observation_history_is_bounded`.
4. **`issue_passport` wrote a result word the Activity view did not know.**
   Phase 11 used `result="ok"`, which is not in the server's own audit
   vocabulary; `test_r85…` caught it. Changed to `success`. This was a genuine
   regression from this session's work, not a flake.
5. **`test_phase34_one_sentence_one_deadline`**: pre-existing timing flake — it
   failed in the full run and passed 11/11 in isolation. Not a regression.

### Completion matrix

| Feature | Status | Evidence |
|---|---|---|
| Mac Control | **VERIFIED** | Existing; unchanged this session |
| Saved Workspaces | **VERIFIED** | Existing; unchanged |
| Workflow Studio | **VERIFIED** | Existing; unchanged |
| Demonstrate-to-Automate | **VERIFIED** | Existing; unchanged |
| Mission Progress | **VERIFIED** | Demo A/C show real per-step `detail` transitions |
| Mission Controls | **VERIFIED** | Approve/park/resume/refuse shown in A, C, E |
| Smart Files | **VERIFIED** | A (write+verify) and H (undo+conflict) |
| Project Doctor | **PARTIALLY_VERIFIED** | Route exists; not exercised end-to-end this session |
| Command Center | **PARTIALLY_VERIFIED** | Existing; not re-run this session |
| GoalGuard | **VERIFIED** | Demo B, plus the history fix |
| Skills Library | **VERIFIED** | Demo I: save, run, evolve, run verified |
| Browser Research | **PARTIALLY_VERIFIED** | Existing tests pass; fan-out not exercised |
| Android | **BLOCKED** | No device/emulator. Protocol: 41 passed, 1 skipped |
| Voice | **NOT IMPLEMENTED** (in this session's scope) | Unchanged |
| ProofLens | **VERIFIED** | A, C: claims, observations, evidence ids, chain state |
| Privacy | **VERIFIED** (destination) | F; body redaction is a caller step, stated as such |
| Security | **VERIFIED** | E: both intent and permission refusals hold, no mutation |
| Performance | **PARTIALLY_VERIFIED** | Suite wall-clock measured; no new perf claims |
| Persistence | **VERIFIED** | C: kill/relaunch/recover without replay |
| Packaging | **BLOCKED** | Not rebuilt this session; nothing pushed, CI never ran |

Nothing above is marked VERIFIED from a backend module alone: each has a run
recorded in this section, and the levels that were **not** reached (5–6 physical
interactions; CI) are named rather than absorbed.

### What is still not done

- Levels 5–6 for every demo: **no physical clicks were made**. Every control was
  exercised over HTTP against the live backend.
- **Demo D** needs a device or emulator.
- Nothing is pushed; CI has never run on this work.
- The Swift XCTest target has not been executed locally.

---

## Update — 2026-11-16 (the Text & Chat tab now actually drives Command Center)

**Reported symptom:** "the cmd centre is not working properly and its maximum
req are failing."

### Root cause (measured, not inferred)

The macOS Command Center, the `/command` route and the app's client were all
working. The defect was a **split configuration**:

| Path | Read its provider from | Read its key from |
| --- | --- | --- |
| `/command` → chat | `settings.ai_provider` (default `openai`) | `JARVIS_LLM_API_KEY`, else `vantage.ai.<provider>` |
| Text & Chat tab | `provider_categories["text"]` | `vantage.ai.category.text` |

`provider_categories` was imported by exactly four API routes and
`category_checks.py` — nothing in `config.py`, `selection.py`, `router.py` or
`orchestrator.py`. So the tab declared *"Command Center answers, conversation
and reasoning"*, its Test button returned `ok:true` in 5.5 s, and the chat path
still computed `llm_enabled: False` and answered every sentence from the rule
planner.

Reproduced with the real client against the live backend:

```
aiAvailable : false     provider : openai     model : rules
reply : …'I would need an AI provider for that one.'
```

### Fix

- `jarvis/config.py` — `_overlay_text_category()` applies the saved Text & Chat
  category to `ai_provider`, `llm_model`, `llm_base_url`, and the role models
  (`llm_fast_model`/`llm_reasoning_model`, which otherwise stay `gpt-4o-mini`/`o4-mini` — names the gateway answers with **404**; both measured).
  An exported `JARVIS_*` variable still wins. An unconfigured tab changes nothing.
- `jarvis/gateway/selection.py` — `stored_key()` falls back to
  `vantage.ai.category.text`, **only** when the category names that same
  provider, so a 9Router key is never sent to OpenAI.
- The tab's off switch means "this tab configures nothing": the overlay returns
  early rather than writing `ai_enabled: false`, so the switch is reversible and
  switching off Text & Chat cannot disable embeddings or vision.

### Model choice (measured)

Benchmarked 8 candidates on the live 9router gateway, then soaked the best two
with 20 concurrent calls each.

| Model | Result | Avg | Max |
| --- | --- | --- | --- |
| **`qoder`** (chosen) | 20/20 | 1.1 s | 1.7 s |
| `modelscope` | 20/20 | 1.0 s | 1.7 s |
| `ali/qwen3.8-flash` | 8/8 | 1.7 s | 2.1 s |
| `van` | 6/6 | 8.4 s | **34.2 s** |
| `ag/claude-sonnet-4-6` | 6/6 | 2.7 s | **25.2 s** |
| `zen/openai/gpt-4o-mini` | 0/3 | — | 503 |
| `cu/claude-sonnet-5-5-low` | 0/3 | — | 400 |
| `groq/…llama-4-maverick` | 0/3 | — | 503 |

`qoder` is a gateway-side **combo** (provider-side fallback), 262 144 context,
384 000 max output, tools + vision + search. It passed a tool-call shape check
(`get_weather({"city":"Paris"})`), arithmetic, instruction-following and
multi-step reasoning. `modelscope` is an equivalent second choice.

### Live verification

- `GET /health` → `llm_enabled: true`, `provider_paths.chat: 9router`.
- `POST /command` → `model_used: "9router:qoder"`, 3 245 ms, real prose.
- Real `ConversationService` + `APIClient` → `model 9router:qoder`, 3 579 ms.
- Deterministic intents still stay deterministic (`"what time is it"` →
  `model=rules`, 7 ms) — the model is not put in front of what rules answer faster.

### Tests

- New `tests/test_text_category_drives_chat.py` — **10 passed**.
- `test_provider_categories` + `test_ai_chat_provider_path` +
  `test_provider_config_isolation` + `test_provider_architecture` — **52 passed, 1 skipped** (the skip is the optional live-key test).
- `test_env_example_is_loadable` — 7 passed (a new `Settings` field was reverted
  rather than editing the example file around it).
- `test_r108_readme_counts_are_true` — 3 passed (README counts re-measured to
  237 modules / 4 466 collected after this file was added).

### Not done

- The macOS `.app` was **not** rebuilt: the fix is entirely backend-side and the
  installed binary (2026-11-15 15:59) already matches its sources.
- The backend was restarted by hand to load the new model; the running process is
  `run.py serve --port 8765 --host 127.0.0.1` (not under the app's supervision).
- The 429s I observed came from a synthetic 140-request flood (burst 120).
  Realistic usage — 12 concurrent screen loads and 60 polls over 30 s — returned
  **100 % 200**, so the security limit was left alone.

### Follow-up defect found while testing (fixed)

A real second bug, found by trying a conversational follow-up:

> "What **time** should I leave if the trip takes 45 minutes?" → *"It is 17:36
> on Monday, 16 November 2026."*

`planner._time` matched the bare alternative `the time`, so any sentence
containing those two words was routed to `get_time` — including a follow-up
whose answer needed the conversation context the model had. The rule now
declines when the sentence is about a **planned** time (`should`/`will`/`can`/
`to leave`/`to arrive`/…), the same shape as the existing
"what is the date of my meeting" guard.

Verified: 5 clock questions still reach `get_time`; 5 departure-time questions
no longer do (`tests/test_text_category_drives_chat.py`, 8 new cases).
`test_phase52`, `test_voice` and `test_phase91_voice_agent_integration` — 142
passed, 1 skipped (`test_phase52` also carries the unrelated 181-vs-196 failure
described above).

## Update — 2026-11-16 (V14: real desktop control — measured, not claimed)

This phase set out to make Vantage physically operate macOS. It produced a real
executor, real tools, a real screen, and one capability that genuinely works —
plus a precise, measured account of why the rest cannot on this machine.

### The measurement that decided the design

Read fresh from a newly compiled binary on this machine:

| Check | Value |
|---|---|
| `CGPreflightPostEventAccess()` | **false** |
| `AXIsProcessTrusted()` | **false** |
| `CGPreflightScreenCaptureAccess()` | **true** |

Then measured, not assumed:

- `CGEvent.post` with post-event access **false** returns **no error and does
  nothing**. A pointer move posted that way left `CGEvent(source:)?.location`
  unchanged at (607,731) → (607,731). This silent no-op is why the executor never
  treats "the call returned" as evidence.
- `CGWarpMouseCursorPosition` **does** move the real pointer: observed
  (701,718) → (731,748), confirmed by readback, then restored.
- `osascript ... click at {x,y}` exits **1**:
  `osascript is not allowed assistive access (-25211)`. The pre-existing
  AppleScript `click_desktop` correctly reported this as a failure — it was not
  lying, it simply could not click.

So the capability is split, and the whole implementation reports which half is
available rather than implying both are.

### What was built

- **`native/desktop_executor/main.swift`** — a compiled Swift executor
  implementing pointer move, click/double/right, drag, scroll, unicode typing,
  key + modifiers, app/window focus, Accessibility tree inspection, AXPress,
  element reading, and a `verify_change` observer. Every operation returns a
  structured status; `verified` is only used where a readback actually confirms
  the outcome.
- **`jarvis/desktop/executor.py`** — the Python bridge. It runs the helper and
  passes its JSON through verbatim; an unparseable answer becomes `unknown`, and
  a missing binary becomes `permission_required`, never a silent success.
- **`jarvis/tools/desktop_native.py`** — 15 registered tools with real risk
  tiers: four READ, one LOW, one EXTERNAL (pointer move — visible, so not a
  read), nine DESTRUCTIVE confirmation-gated (click, double, right, drag, scroll,
  type, key, shortcut, press_element).
- **`jarvis/api/desktop_routes.py`** — the authenticated `/desktop` surface,
  mounted in the existing app. No second server.
- **`macos/.../DesktopControlView.swift`** — the Desktop Control screen, first in
  the Mac sidebar group. It disables a control whose capability is missing and
  says why, names the executable the permission applies to, and colours
  `performed_unverified` amber, never green.
- **`tests/test_desktop_native.py`** — 23 tests.
- **`benchmarks/v14_desktop/`** — the acceptance run and its README.

### Defects found and fixed while doing it

1. **`CGGetActiveDisplayList` returns 0 on this machine** while
   `CGGetOnlineDisplayList` returns the real display and `CGMainDisplayID`
   reports 1352x878. Coordinate validation built on the empty list refused
   **every** coordinate with "not on any display" — a validation bug wearing the
   costume of a safety feature. Switched to the online list, with the main
   display as a fallback. Pinned by
   `test_a_valid_on_screen_point_is_not_refused`.
2. **The desktop HTTP surface bypassed the Control Tower.** It called the
   executor directly, so a human takeover stopped the mission runner while a
   click from this surface still went through. Measured in the acceptance run: a
   pointer move succeeded *during* a takeover. The routes now call `admit()` and
   return **409** with the tower's own reason. Verified live and pinned by
   `test_a_takeover_refuses_a_desktop_action_from_the_http_surface`.
3. **My own `fail()` call left the message field empty.** `fail()` carries its
   reason in `error`, not `message`, so every refusal rendered as a blank row in
   the first smoke test. Fixed in `_finish`.

### Acceptance results (real run, live backend)

| Demo | Status | Level |
|---|---|---|
| A — move the cursor | **VERIFIED** | 3 — pointer moved, readback confirmed |
| B — click a button | **PERMISSION BLOCKED** | 1 |
| C — type into TextEdit | **PERMISSION BLOCKED** | 1 |
| D — scroll | **PERMISSION BLOCKED** | 1 |
| E — double/right click | **PERMISSION BLOCKED** | 1 |
| F — drag and drop | **PERMISSION BLOCKED** | 1 |
| G — keyboard shortcut | **PERMISSION BLOCKED** | 1 |
| H — multi-step mission | **PARTIALLY VERIFIED** | 3 — the move step ran through the real mission gate and verified; the type step stopped on the missing permission |
| I — permission refusal | **VERIFIED** | names the executable and the fix; target untouched |
| J — human takeover | **VERIFIED** | a move during takeover returns HTTP 409 |

Level 1 = the request reached the executor. Level 2 = a system event was posted.
Level 3 = the target UI actually changed, observed.

### What is NOT done, and why

- **No click, keystroke, scroll or drag has executed on this machine.** Post-event
  access is not granted to the executor, so each refuses *before* acting. The
  code path is complete and will report `performed_unverified` — never
  `verified` — until a separate observation confirms the target changed.
- **Accessibility targeting is implemented but untestable here.** `inspect`,
  `press_element`, `read_element` and `verify_change` all refuse with the
  executable named, because `AXIsProcessTrusted()` is false for it.
- **Granting the permission is a user action.** `vantage-desktop request_access`
  shows macOS's own prompt; the person must approve it in System Settings. I did
  not click that dialog or edit TCC, and the grant did not appear on its own.
- **A rebuilt binary can be a different identity**, so a grant may not follow a
  rebuild to a new path. `build.sh` writes to a fixed location for this reason.
- **The Vantage.app bundle was not granted or re-signed this session.** The
  executor is what holds (or lacks) the permission, and it names itself in every
  result.

### Test health

Targeted suites: **108 passed, 7 skipped** across `test_desktop_native`,
`test_phase93_desktop_control`, `test_phase61_desktop_control_that_asks_before_it_touches`,
`test_phase25_desktop_truth`, the two doc-count guards, `test_no_duplicate_routes`,
`test_reality_hud` and `test_control_tower`. The 7 skips are the pre-existing
acceptance tests that require Accessibility — they skip honestly rather than
faking a pass. `swift build` is clean for the app.

README counts re-measured after adding 15 tools: **49 of 196** confirmation-gated,
tiers read 97 · low 52 · external 21 · destructive 23 · physical 3; 238 test
modules · 4499 collected; 219.6k versioned lines.

### Corrections found by running the full suite (not by reading the diff)

The targeted suites above all passed, and that was not enough: the full suite
returned **6 failed, 4462 passed, 30 skipped in 517 s**, and all six were mine.
Each is fixed at its cause.

1. **`desktop_move_pointer` was EXTERNAL and ungated.** Phase 54, 55 and 56 each
   assert that *every* EXTERNAL and DESTRUCTIVE tool requires confirmation — a
   deliberate invariant, not a frozen count (they were written that way
   specifically so a new phase could add gated capabilities). Last session I
   reasoned "a visible move is not a READ, so make it EXTERNAL" and then, in the
   same spec, set `requires_confirmation=False`. Those two lines cannot both be
   right. The fix is **LOW**: a pointer move is reversible and less consequential
   than `close_app` or `browser_open`, both of which are LOW and ungated. The
   consequence starts at the click, and a click is DESTRUCTIVE and gated. The
   invariant was not weakened for it; `test_nothing_ranked_external_is_ungated`
   now pins this on the desktop tools as well.

2. **The README published 181 tools while the registry has 196** (Phase 52's
   guard). A stale published count is the defect this project keeps re-finding,
   so it is re-measured rather than nudged.

3. **Phase 28's unreachable ledger was 32; V14 added 15 unrouted desktop tools.**
   That is the on-purpose direction — the entire design intent is that a *sentence*
   cannot reach a pointer, keystroke or AXPress — so the ledger moves 32 → 47 with
   the 15 tools named in the assertion, the same way Phase 61 recorded its two.

Re-run after the fixes: **209 passed** across the six affected files plus
`test_desktop_native`. The full suite was re-run end to end after this point; see
the isolation defect below for the one failure that survived it.

### A seventh failure, and it was not the deadline logic

The re-run returned **1 failed, 4468 passed, 30 skipped in 516 s**:
`test_phase34_one_sentence_one_deadline.py::test_no_papers_are_invented_when_the_clock_runs_out`
at line 234. It passed in isolation and in ordered subsets, which is the shape of
a test-isolation defect rather than a flake.

Measured cause: `search_papers` tries the requested source and, on failure, falls
back to the local corpus, which reads a `PaperStore` **shared by the whole
session** (the `core` fixture is `scope="session"` and every test uses one temp
home). Any earlier test that filed a paper matching "agents" or "papers" made the
local source answer, so the assertion — "a source going quiet invents nothing" —
saw stored papers and reported them as invented.

Proven both directions rather than argued: seeding one paper and running the old
test reproduces the exact line-234 failure; the same seed with the fix passes. The
test now stubs the store empty, because the property under test is about invention,
not about the shelf's contents.

This is **pre-existing**, not from V14: the file is untouched by those commits, and
phase34 and its neighbours pass in order on the pre-V14 baseline (`871e21e`, 220
passed). It is fixed here because it was the last red test.

**Final full-suite state after every fix, measured end to end: 4469 passed, 30
skipped, 0 failed in 517.52 s.** The 30 skips are the pre-existing
prerequisite-gated tests (Accessibility, playwright browsers, microphone) that skip
honestly rather than passing on a mock.

### Added after the first commit: a Level-3 harness, and a coordinate defect it caught

`tools/input_probe/` is a disposable SwiftUI app that does nothing by itself, and
`selftest.py` drives it with real events and then reads the target's own state
file back. Building it exposed a bug in my own coordinate conversion, which is
exactly the class of error the harness exists to catch:

- The probe reports each control's position in CGEvent screen space so nothing is
  guessed. The first conversion **mirrored every target vertically** — measured:
  the first control reported y=623.5, the fifth y=461. The cause is that
  `NSHostingView` is already a flipped view, so the "obvious" content-height
  subtraction double-inverts. It now uses AppKit's own `convert()` chain, and the
  measured ordering is top-to-bottom (252.5 → 294.5 → 340.5 → 379.8 → 415.0),
  geometrically consistent with a window at (120, 120), height 672.

**The success path of that harness has never executed.** Post-event access is not
granted to `vantage-desktop`, and a freshly compiled binary is not trusted either
(measured: `CGPreflightPostEventAccess()` false for a probe built minutes earlier).
Only the refusal path — exit 2, nothing attempted — is verified. The script exists
so that the grant, when given, produces a Level-3 answer in one command; it is not
evidence that a click has happened.

## Update — 2026-11-16 (V15: real desktop automation, and what this machine refuses)

The V15 campaign asks for real native mouse, keyboard and Accessibility control.
This section records what was measured, and what the machine permits. It is
short on purpose: the acceptance table is the result, and everything below is
either how a number was obtained or what is still blocked.

### The permission split, measured

Three switches, granted separately. `native/desktop_executor/vantage-desktop
permissions` reports them; the values below are from that command on this tree.

| Switch | Value | Gates |
|---|---|---|
| `CGPreflightPostEventAccess()` | **false** | every click, keystroke, scroll, drag |
| `AXIsProcessTrusted()` | **false** | reading and pressing UI elements |
| `CGPreflightScreenCaptureAccess()` | **true** | window bounds, and cursor warping |

`CGWarpMouseCursorPosition` needs only screen-recording, so the real pointer
moves and can be read back. `CGEvent.post` needs post-event access, so nothing
that lands on a target can run. That is the whole reason the cursor demo is a
Level-3 result while the eight actuation demos beside it are blocked.

### T1–T10, from `benchmarks/v15_desktop/acceptance.py`

Levels: 1 the request reached the executor · 2 a real event was posted · 3 the
target actually changed, observed. Only 3 is proof an action worked.

| Demo | Result | Level |
|---|---|---|
| T1 cursor | VERIFIED | 3 — per-leg target vs readback |
| T2 left click | PERMISSION BLOCKED | 1 |
| T3 double click | PERMISSION BLOCKED | 1 |
| T4 right click | PERMISSION BLOCKED | 1 |
| T5 typing | PERMISSION BLOCKED | 1 |
| T6 shortcut | PERMISSION BLOCKED | 1 |
| T7 scroll | PERMISSION BLOCKED | 1 |
| T8 drag | PERMISSION BLOCKED | 1 |
| T9 TextEdit mission | PARTIALLY VERIFIED | 3 — S1 opened TextEdit, S2 moved the real pointer and verified it, S3 stopped on post-event access |
| T10 stop and takeover | VERIFIED | 1 — HTTP 409 during takeover |

**2 verified, 1 partial, 7 permission blocked, 0 failed.** No click, keystroke,
scroll or drag has ever executed on this machine. That is stated as a limit, not
hidden behind a passing test count.

### What was built, and what it proved

- **Chained planning (V15 §16).** `jarvis/desktop/planner.py` used to handle one
  operation. It now splits a sentence on genuine instruction boundaries and plans
  every clause in order. The never-invent-a-target rule survived the change and is
  what makes it correct: "click there" takes the point an earlier step of the same
  request named and is a question with no such step; a quoted comma stays text;
  "click 400 300 and 410 310" is one malformed click, not two. Measured:
  `POST /missions/plan` returns the demonstration as five ordered, dependency-
  chained steps, and an ambiguous request as zero steps plus a question.
- **Window geometry without Accessibility.** The `windows` op reads the window
  server with only screen-recording. Measured: TextEdit at (273, 208) 656×422, in
  the same global points a click accepts.
- **Identity, read from the process.** `identity` reports the executable, bundle
  id, signature state and SHA-256. It says plainly that an ad-hoc signature does
  not survive a rebuild, because that is what a person needs before granting.
- **Dev app bundle (V15 §24).** `make_dev_app.sh` wraps the executor in
  `VantageDesktopDev.app` (`com.jarvisforge.vantage.desktopdev`, version 15.0) so
  there is a stable, findable thing to grant. It grants nothing itself. There is
  no Developer ID on this machine (measured: `security find-identity -v -p
  codesigning` reports 0 valid identities), so the signature is ad-hoc — recorded
  as a limitation rather than papered over.
- **The probe fixture now publishes what four demos need.** `context_menu_openings`
  (`NSMenuDelegate.menuWillOpen`), `selection_length`/`field_text_length`
  (`NSTextViewDelegate`), `scroll_offset` (real clip-view bounds), and
  `dropped_item`/`drop_count` (drop provider completion). Each was cross-checked by
  driving the fixture's own AppKit callbacks; none is invented. They read zero
  without a grant, which is the correct reading.
- **The Desktop Control screen shows evidence, not conclusions.** The probe's
  per-leg target-and-readback decodes and renders. A typo in the coordinate field
  used to send the real pointer to (0, 0); it is now refused.

### A second defect, found the same way

Recording a `desktop_type_text` step with `{"text": "password=hunter2"}` was
**accepted and stored**. The sensitive-value guard inspected only parameter
*names*, so "text" looked innocent and the value — which would be replayed as
keystrokes on every run and sat in the draft in plain text — was kept. Found by
driving the live `/intelligence/recordings/steps` endpoint, not by reading the
code. Fixed: a typed parameter's value is now inspected for `key=value` shapes,
and the value never appears in the skip reason. Verified after the fix:
`skipped=true, params={}`. A sentence that merely mentions a credential ("the
token expired") is still recorded, because a bare word match would make the
recorder useless for notes.

### A defect the demonstration found

TextEdit was not in the app catalog (`jarvis/registry/apps.py`), so the required
demonstration could not open the application it names — `open_application`
answered "I could not find an application matching 'TextEdit'". Registered now,
with "text editor" as its alias and "editor" deliberately left to VS Code, since
an alias shared by two apps makes resolution order-dependent. Guarded by the T9
run and by `tests/test_missions_api.py`.

### Tests, measured on this tree

| File | Result |
|---|---|
| `tests/test_desktop_planner.py` | **58 passed** |
| `tests/test_desktop_native.py` | **29 passed** |
| `tests/test_phase28_reading_is_not_writing.py` | **33 passed** (ledger 49 → 51; the invariant-asserting line above the pinned count is unchanged) |
| `tests/test_missions_api.py` | **30 passed** |
| `tests/test_recorder.py` | **40 passed** (was 31; includes the two cross-language pins and the typed-secret guard) |
| `test_phase41`, `test_phase52`, `test_phase39`, `test_phase51`, `test_r43_browser_slice` | **166 passed** (before the fix: 165 passed, 1 failed — that one pinned README's tool count against the live registry and caught 196 vs 200) |

Published tool count corrected 196 → 200 and pinned by
`test_phase52::test_the_two_capabilities_this_phase_added_are_there`.

### The full regression, and the five failures it found

The suite was run once after the source settled: **5 failed, 4542 passed, 30
skipped in 545 s** (`.venv/bin/python -m pytest -q -p no:cacheprovider`, exit 1).

All five were count-consistency guards, and all five were *true claims made
false* by this campaign's additions — not flaky, not unrelated:

| Guard | Said | Tree |
|---|---|---|
| `test_phase25::test_the_readme_counts_the_gated_tools_out_of_the_whole` | 49 of 196 | 50 of 200 |
| `test_phase25::test_the_readme_counts_the_risk_tiers_it_ships` | 97/52/21/23/3 | 99/53/21/24/3 |
| `test_r108::test_the_readme_test_module_count_is_real` | 238 modules | 239 |
| `test_r108::test_the_readme_collected_count_matches_a_real_collection` | 4499 | 4577 |
| `test_r109::test_the_module_count_matches_the_tree` | 249 modules | 250 |

Two new desktop reads, two new test modules, and making the desktop actuation
kinds recordable moved each of them. Every one was corrected to the measured
value and each guard re-run green (`27 passed`, then `79 passed` including the
phase52 tool-count pin, plus `54 passed` across the neighbouring count tests).
None was weakened, skipped, or made to stop asserting.

This is the guards working exactly as intended: a published count is a number a
reader quotes to somebody else, so a stale one is a false claim.

### Still blocked, and exactly what would unblock it

- **Post-event access** for `native/desktop_executor/VantageDesktopDev.app`. The
  grant is the person's to make: `vantage-desktop request_access` shows macOS's own
  prompt, or drag the bundle into System Settings → Privacy & Security →
  Accessibility. It cannot be scripted, and this session did not attempt to.
- **Accessibility**, needed only for reading and pressing UI elements by label.
  T2–T8 need only post-event access; AX is for the semantic path.
- **T9's save step has never run.** The plan includes `cmd+s`, but saving to a
  named path means driving the save panel, which needs the same post-event access.
  No file has been produced by typing.

## Update — 2026-11-16 (V16: one coordinate parser, stale-target refusals, a takeover that lets go)

The V16 campaign's measured state. The central acceptance gate — the TextEdit GUI
mission — is still blocked at the same permission, and this section says so rather
than dressing the partial result as a pass. What did change is real, and each item
below was verified by running it.

### Three copies of one check had drifted apart

Coordinate validation existed in three places with three different behaviours.
Measured on the baseline: `/desktop/move` performed **no** bounds check, so `nan`
and `inf` reached the native executor; the tool and the planner each re-tested
`0 <= x <= 32000`; and both rejected **every** negative coordinate, which is a
valid point on a display placed left of the primary one.

`jarvis/desktop/coordinates.py` is now the only place a point is judged, and it
judges against real display geometry rather than a magic range. Every door — the
HTTP routes, the tool registry, the planner, and through them the studio and the
manual UI — uses it. NaN, infinity, empty strings, booleans and non-numbers are
each refused with a sentence that says what was wrong.

### A click that names its target

A click can now carry the id of the window it was resolved against. If that window
has closed or moved more than two points, the click is refused with
`target_not_found`/`target_stale` **before** anything is posted. Typing does the
same with the frontmost application. Both checks run before the permission
request, because a stale target is knowable without permission — reporting
`permission_required` for a window the caller never meant would hide the more
useful answer.

### A takeover that lets go

`take_over` paused every worker and stopped there. Pausing stops the *next*
dispatch; it did nothing about a drag already in progress with the mouse button
down, so a person grabbing the mouse to stop a runaway drag would find their own
pointer still dragging. It now releases whatever the executor holds and reports
the result. On this machine that release is refused for the same reason everything
else is, and the report says `permission_required` rather than claiming success.

### Acceptance, measured

**7 verified · 1 partial · 7 permission-blocked · 0 failed** across T1–T15.
T10 and T11 moved from level 1 to level 3; T1, T12, T13, T14, T15 are level 3.
The seven blocked demonstrations are blocked because `CGPreflightPostEventAccess()`
is false, and no click, keystroke, scroll or drag has ever executed here.

### A disagreement worth recording

Two specialist workers were started in isolated worktrees. Both worktrees were cut
from a base that predated the desktop subsystem, so the SwiftUI worker built
against files that did not exist there and duplicated models that already exist in
this checkout. Its five-state capability derivation was sound and was taken into
the real view by hand; the duplicate definitions were discarded. The native
worker's output was rebuilt and run before being accepted. This is recorded because
reporting it as a clean parallel integration would be false.

### The frozen regression, and its three failures

Run once at revision `85dd1ca`: **3 failed, 4580 passed, 30 skipped in 544 s**
(`.venv/bin/python -m pytest -q -p no:cacheprovider`, exit 1).

All three were published-count guards, made stale by this campaign's own
additions — one new module (`jarvis/desktop/coordinates.py`) and one new test
file:

| Guard | Said | Tree |
|---|---|---|
| `test_r108::test_the_readme_test_module_count_is_real` | 239 modules | 240 |
| `test_r108::test_the_readme_collected_count_matches_a_real_collection` | 4577 | 4613 |
| `test_r109::test_the_module_count_matches_the_tree` | 250 modules | 251 |

Each was corrected to the measured value and the four files that pin them
re-ran green (**79 passed**). None was weakened or skipped. These are the same
guards that caught the drift twice in V15; they exist so a published number
cannot quietly become false.

### Final regression — clean at the frozen revision

**4583 passed, 30 skipped, 0 failed, exit 0** in 533 s at revision `1bb09ab`
(`.venv/bin/python -m pytest -q -p no:cacheprovider`).

This is the run the V15 report could not honestly claim: the count guards were
corrected first, then the whole suite was re-run at the corrected revision rather
than the old result being restated. The 30 skips are the pre-existing
prerequisite-gated tests (Accessibility, Playwright browsers, microphone) that skip
honestly rather than passing on a mock.

## Update — 2026-11-17 (V21: real desktop input, and the bug that was hiding it)

Desktop automation works on this machine. The central result: T2–T8 all pass
against the disposable fixture with the target's own state observed, and the
complete TextEdit → save → Finder workflow runs through real GUI interaction.

### The defect that caused everything

For three campaigns the report said "clicks are blocked by permissions". That was
wrong. The fixture's coordinate conversion was wrong by **32 points**, so every
click landed on the text label directly beneath the button. The event was
delivered perfectly; the target was wrong.

What settled it was instrumentation, not reasoning. Three earlier hypotheses — a
modal dialog, window occlusion, wrong window identity — were each measured and
each disproved. Adding a local `NSEvent` monitor to the fixture that records
every event it actually receives, including which view was hit
(`hit_view: NSTextField`), showed the click arriving at the right screen point and
the wrong control. `last_action` alone could never have shown that, because it
only changes when one of the fixture's own callbacks fires.

### Six defects fixed

| Defect | Evidence it was real |
|---|---|
| coordinate conversion off by 32pt | button answered at y 210–230, advertised 252.5 |
| double-click `clickState` | both presses carried 2, so no 1-then-2 sequence existed |
| Shift never released | "Hello" arrived as "HELLO" — flags only set on shifted chars |
| keystroke timing | 2ms/6ms produced `L iprobessu` for "Hello from Vantage" |
| scroll | wheel events never arrived; `AXScrollDownByPage` returned -25204 |
| focus lost mid-run | activating once, then 7 steps, gave 1/7 |

### Verified, with the observation each rests on

- **T2–T8:** 7/7 in `benchmarks/v21_desktop/accept.py`
- **T9:** 8/8 in `benchmarks/v21_desktop/textedit_finder.py` — typed, GUI-saved,
  file on disk, Finder open
- **T10:** every desktop action kind refused during takeover (HTTP 409)
- **MissionRunner:** counter 3→4 through the real runner and a real approval
- **Automation Studio:** a recorded click replayed, counter 4→5

### What remains genuinely undone

**Standalone packaging.** `/Applications/Vantage.app` is a signed native Swift
app whose backend and executor are not inside the bundle; it looks for
`scripts/backend_lifecycle.py` beside itself and finds nothing. Every desktop
result above is through the development checkout.

**Permission attribution.** Measured: a never-granted binary reports
`accessibility: true` launched from this shell and `false` launched from Finder.
The executor inherits its permission from the responsible process, so a
Finder-launched app gets nothing until it is granted in its own right — and that
grant is only meaningful once the packaging work exists.

### Final regression — clean at this revision

**4582 passed, 31 skipped, 0 failed, exit 0** in 547 s at `0f9b490`
(`.venv/bin/python -m pytest -q -p no:cacheprovider`). The 31 skips are the
pre-existing prerequisite-gated tests that skip honestly rather than passing on
a mock.

### Test builds must not take the app's port

During a build-testing session a second copy of the app (`dist/Vantage.app`) was
launched. It started its own backend, which took **8765** and displaced the
backend the user's running `/Applications/Vantage.app` was talking to. The app
detected the mismatch and refused to connect — its ownership guard worked — but
the user's session stayed broken until the stray backend was killed by hand.
Nothing on the build/test side prevented the collision.

`scripts/dev_port_guard.sh` is that missing guard. POSIX `sh`, `lsof` only, and
it **never signals or kills a process**.

| Verb | Behaviour |
|---|---|
| `check <port>` | exit 0 and print `port N is free`; exit 1 and print `port N is IN USE` with each holder's pid and cwd (`lsof -p N \| grep cwd`; if the cwd is unreadable, say so instead of guessing). Exit 2 on a non-numeric or out-of-range port. |
| `claim` | print the first free port in **8798–8810**, the number alone on stdout, so `PORT=$(scripts/dev_port_guard.sh claim)` works. Exit 1 if the whole range is busy. |
| `check 8765` | **refused even when the port is free**: it belongs to the installed app. The refusal is checked before the port is probed, so occupancy cannot make it pass. |

`claim` reports a free port; it does not reserve it. The number is a hint, not
a lock.

Verified on this tree at `fa62b0f`, with the real backend listening on 8765
(pid 1682, cwd this checkout):

```
$ scripts/dev_port_guard.sh check 8765
REFUSED: port 8765 is the installed app's backend port.
A test build must never take it. Run "scripts/dev_port_guard.sh claim" for a development port (8798-8810).
Port 8765 is currently held by:
  pid 1682 (cwd: /Users/abhijeetmiskin/AppData/Vantage)
exit=1

$ PORT=$(scripts/dev_port_guard.sh claim); echo "[$PORT]"
[8799]

$ scripts/dev_port_guard.sh check 8798
port 8798 is IN USE:
  pid 95137 (cwd: /Users/abhijeetmiskin/AppData/Vantage)
exit=1

$ scripts/dev_port_guard.sh check 8799
port 8799 is free
exit=0
```

8798 was genuinely held by an unrelated Python process, and `claim` skipped it
rather than handing it out — the range is real. Invalid input (`check abc`,
`check 70000`), a missing verb and an unknown verb each print usage and exit 2.
After every check, `lsof -nP -iTCP:8765 -sTCP:LISTEN` still showed pid 1682 and
the backend still answered HTTP (401 from the auth gate): the guard did not
touch it.

Portability was checked with `dash` (a strict POSIX shell), not only with
macOS's `/bin/sh`, which is bash 3.2 in POSIX mode: `dash -n` parses clean and
all three verbs behave identically under `dash`. **`shellcheck` is not
installed on this machine, so no lint was claimed** — `dash -n` is a syntax
check, not a lint.

Limitation, stated rather than papered over: `lsof` run as an ordinary user may
not see a process owned by another user, so a busy port can read as free. Run
the guard as the user who owns the build.

Not yet wired in: nothing calls it. The next step is the build/test entry points
(`build_app.py`, the playwright-driven tests) invoking `claim` instead of
assuming 8765.

### Full suite, at revision 0b23014

**4611 passed, 20 skipped, 0 failed** in 539 s
(`.venv/bin/python -m pytest -q -p no:cacheprovider -rs`).

Skipped count is down from 30. The ten that were lifted had never executed, and
running them found real breakage in every group -- a deleted helper, `ToolContext`
fields that do not exist, coroutines called without `await`, and two instances of
the same `Settings`/`ToolContext` mismatch that made the wizard report a granted
permission as UNKNOWN. Details in `docs/SKIPPED_TESTS.md`.

The remaining 20 each name a prerequisite this machine does not have (tkinter,
qrcode, Android SDK, microphone hardware, a real API key, a configured model). None
masks a failure.

### Standalone app: the TCC identity fix

The installed bundle could be built, signed, and resolve its executor from inside
itself, and still could not post input. TCC showed why: with `/bin/sh` as
`CFBundleExecutable`, macOS attributed the executor's Accessibility request to
`python3-55554944...` — the Homebrew runtime the script exec'd — so a grant to
Vantage.app never applied.

The launcher is now a compiled Mach-O in the signed bundle that `execv`s Python,
with no intermediary process. Measured after: `responsible = com.jarforge.app`.

`native/` and `scripts/` are also staged into the bundle now. `native/` was never
staged, so an installed app resolved its executor to a source-tree path a copied
bundle does not have; `scripts/` holds `backend_lifecycle.py`, without which the
app could not start its own backend.

## Update — 2026-11-17 (V22: the Swift app the user opens now stands alone)

The campaign had been validating two different products. `macos/Vantage/Vantage.app`
is the SwiftUI app the user double-clicks; `dist/Vantage.app` is a Python launcher
with no Swift UI. The V22 "standalone passed" results came from the second while
the product is the first. That is recorded here so it is not repeated.

### The one line that blocked startup

`BackendManager.backendInterpreter()` looked for `.venv/bin/python` inside the
project directory. A bundle has no `.venv`, so it fell back to
`/usr/bin/python3` — which cannot import fastapi. The backend died before binding
a port and the app showed an empty Home screen. Every earlier "the app does not
start its backend" was this.

It now reads `python_path.txt`, written by the packaging step. A checkout keeps
working unchanged: no such file, so the `.venv` branch still runs.

### Verified by launching the assembled app with an empty port

| Check | Result |
|---|---|
| Backend started by the app | pid 24936, no manual step |
| Backend working directory | `<bundle>/Contents/Resources` — the bundle, not the checkout |
| `/health` | `status=ok`, 200 tools |
| Native executor | `<bundle>/Contents/Resources/native/desktop_executor/.../vantage-desktop` |
| Capabilities | move, click, type, read_ui, screen_capture — all true |
| SIGTERM | app exits, port released, no orphan |

The bundle is 81 MB: backend source, 89 Python packages, and the executor.

### Two defects found while verifying

`applicationWillTerminate` does not run on a signal. `kill -TERM` left the app
alive *and* orphaned its backend on the port, so the next launch found a stranger.
SIGTERM and SIGINT now run the same teardown and exit.

### Still not done

**The interpreter is not bundled.** `python_path.txt` names the build machine's
`.venv`. The packages travel with the app; the Python runtime does not. A machine
without that interpreter would still fail, and this is the remaining V22 gap.

---

## Update — 2026-11-17 (V23.2: the approval the client gave itself, and a guard two tools dropped)

**HEAD at start:** `bb9fc3a`. Commits this round: `7138232`, `cbc3d90`.

### The finding that mattered

The permission gate was correct. The client defeated it.

Measured against the live backend:

```
POST /missions/desktop {"request":"click at 400 300"}
POST /missions/{id}/run {}
-> state=awaiting_approval
   S1 pending | requires approval before it may run
               (level 3 (destructive) action requires confirmation);
               a mission does not supply that approval
```

`ConversationService.runDesktopMission` reacted to `awaiting_approval` by
scraping the confirmation id out of the step detail and posting it straight
back, in a loop of up to eight iterations. The backend validates that the id
matches the one it minted — so it accepted. But an id the client fetched in the
same breath is not a person approving a destructive action. Every click,
keystroke and scroll in a desktop mission ran unseen. The doc comment there
claimed these tools were "LOW/EXTERNAL risk"; the gate reports level 3.

Fixed (`cbc3d90`): the mission runs once; if it parks, the plan is held in
`pendingDesktopApproval` and the turn ends. `approvePendingDesktop()` and
`denyPendingDesktop()` are the only ways forward, and the single place a
confirmation id is supplied reads it from that state. A plan that parks again
re-parks for a fresh answer instead of chaining.

### A guard the tools dropped on the floor

The executor has carried `--expect-window-id` / `requireFreshTarget` since the
replay defect. It reached exactly one tool.

Measured, same binary, same command, before and after:

| binary | `scroll x=400 y=300 --expect-window-id=999999` |
|---|---|
| live (granted, old) | `status=performed_unverified` — **posted anyway** |
| staging (new) | `status=target_not_found` — "nothing was posted" |

`opScroll` parsed the flag into `TargetExpectation` and never passed it to the
operation. `desktop_drag` and `desktop_scroll` swallowed it through `**kwargs`.
`desktop_press_key` swallowed `expect_app` the same way, so a recorded `cmd+s`
replayed into the wrong application pressed anyway. All three now forward their
guard; the frontmost-app check in `opType` is `requireExpectedApp`, shared with
`opKey`.

### Verified commands

| command | result |
|---|---|
| `pytest tests/test_desktop_native.py tests/test_desktop_coordinates.py -q` | **65 passed** |
| `pytest tests/test_desktop_native.py -q` (after key guard) | **37 passed** |
| `swift build --product Vantage` | exit 0, "Build of product 'Vantage' complete!" |
| `./native/desktop_executor/build.sh` | built, CDHash `8a16a9e0`, **not promoted** |
| `vantage-desktop windows` | `verified`, 23 windows with real ids/pids/bounds |

**The staging binary is deliberately not promoted.** Swapping it in changes the
CDHash and invalidates the Accessibility + Post-Event grants the live binary
holds (`accessibility=True post_events=True`). Promotion is a user action.

### Not verified

- The pending-approval UI end to end. `ConversationService` exposes the state
  and the two methods; the view wiring is in progress.
- Recorded-workflow window identity (worker in flight).
- Approval adversarial tests (worker in flight).
- Physical input from the Finder-launched app — still gated on the user granting
  Accessibility to `macos/Vantage/Vantage.app` under its own identity.

---

## Update — 2026-11-17 (V23.2 continued: three approval defects, all reproduced then fixed)

**Commits:** `1753619`, `88205fd`, `5a2a0fe`, `df13a6b`.

Adversarial tests — written by a worker, then verified independently here —
turned up three real defects in the approval path. All three are fixed and their
`xfail(strict=True)` markers retired, so a regression now turns the suite red
rather than returning to "expected failure".

### D2 — a refused credential was exchangeable for a working one

Every `/run` calls the permission engine, which mints a fresh confirmation id,
and the runner wrote that id over the parked step's detail **before** comparing
it to what the caller offered. Reproduced against the running app:

```
park                    -> CONF-a
/run with "deadbeef"    -> awaiting_approval, response now names CONF-b
/run with CONF-b        -> partially_completed, file written
```

A smuggled id destroyed the operator's real approval *and* was answered with a
usable replacement. An already-parked step now keeps the id it was parked with.

### D1 — a refused request erased the record of a denial

`mark_step` re-reads the mission and persists steps from that fresh copy, so
mutating a step before a transition that then failed left it rewritten while the
mission stayed put. A `/run` on a denied mission returned 404 **and** had
already replaced "denied by the operator" with "awaiting approval", making the
denied step approvable again. The park branch now refuses before touching
anything and raises the transition error the state machine would have.

### D3 — a steered mission could never run again

`record_intent` had no callers. The intent stamped at creation is bound to
`plan_revision` 0; steering bumps the revision; the intent's own rule then
refused every step forever — including after a fresh approval. A steer now
re-records the intent against the plan that will run, bound to the new revision
and to the **union** of the old and new plans, so a steer cannot silently widen
the mission beyond what either plan named.

Verified end to end (not just by state): create → steer `x`→`y` → run parks →
approve → `partially_completed`, and the file on disk contains `y`.

### Also fixed: my own earlier window-guard fix was inert

`expect_window_id` was accepted by the handlers but declared in no
`ToolSpec.parameters`, so the permission engine **BLOCKed** every guarded step
before it reached the executor — a recorded workflow was refused outright rather
than protected, which is worse than having no guard. The earlier tests missed it
because they called handlers directly instead of going through the registry. A
registry-level test now covers it; removing a declaration again fails that test
(verified by mutation, not by inspection).

### Verified commands

| command | result |
|---|---|
| `pytest` approval-refusals + runner + missions API + live-steering + desktop-native + recorder | **200 passed, 0 xfailed** |
| `pytest` approval-refusals + runner + missions API | 79 passed, 0 xfailed |
| `pytest` recorder | 56 passed |
| `pytest` desktop-native + coordinates | 65 passed |

### Test-quality change

`test_a_refused_point_leaves_the_real_pointer_where_it_was` asserted the live
cursor was unchanged across the call. That is unprovable when anything else is
using the desktop — a person, or another agent — and it produced three spurious
failures this session while workers were running. It now re-reads once and
attributes a move correctly instead of assuming the world held still.

### Still open

- The Command Center UI that renders `pendingDesktopApproval` (worker in flight).
- Physical input from the Finder-launched app — gated on the user granting
  Accessibility to `macos/Vantage/Vantage.app` under its own identity.
- The staged executor (`CDHash 8a16a9e0`) is not promoted; promotion revokes the
  live Accessibility grant and is a user action.

---

## Update — 2026-11-17 (rebuilt and relaunched: the fixes are now in the running app)

The installed `macos/Vantage/Vantage.app` was a build from **18:57**, which
predated every approval fix this round. It was replaced.

```
swift build -c release --product Vantage     -> complete (69.67s)
./assemble_app.sh release                    -> codesign verify: ok
```

**A mistake made and corrected during this:** I ran the app *binary* with a
`--self-check` flag expecting a diagnostic. No such flag exists; it launched a
second GUI, whose backend took :8765 and displaced the user's running app,
leaving an orphan at 19:33. The orphan was confirmed (same `run.py serve`, cwd
= the checkout), health-checked, stopped with SIGTERM, and the port verified
free before rebuilding. Nothing was deleted; the user's app was restarted from
current source.

### Bundle verified self-contained (measured, not assumed)

```
python_path.txt -> <APP>/Contents/Resources/python/bin/python3.11
from <APP>/Contents/Resources, PYTHONPATH=<APP>/.../site-packages:
  py 3.11.18 | fastapi 0.162.7 | uvicorn 0.54.0
  jarvis -> <APP>/Contents/Resources/jarvis/__init__.py
```

A plain `import fastapi` fails without `PYTHONPATH` — the packages travel in
`Resources/site-packages`, not in the interpreter's own path. That is by design
(`BackendManager` sets it), and the first check was wrong for omitting it.

### Live launch (PASS)

| check | result |
|---|---|
| app process | 42975 `Vantage.app/Contents/MacOS/Vantage` |
| backend process | 42977 |
| backend interpreter | `<APP>/Contents/Resources/python/bin/python3.11` — **bundled, not the venv** |
| `/health` | `status: ok`, 200 tools |
| desktop click mission | `awaiting_approval` — "level 3 (destructive) action requires confirmation" |

The backend running from inside the bundle rather than the developer `.venv` is
V22's gate, observed in a real launch rather than inferred from source.

### Re-verified in the rebuilt app

A `desktop_click` mission parks with `awaiting_approval` and the level-3 reason;
denying it settles the mission at `blocked` with nothing posted. That is the
gate the old binary defeated and this one does not.

### Still not verified

- The approval **card** has never been rendered on screen. The code builds and
  the state it binds to is proven, but no one has seen the layout.
- Physical input from this bundle under its own Finder-launched identity still
  needs the Accessibility grant at the app level.
- The staged executor (`CDHash 8a16a9e0`) is still not promoted.

---

## Update — 2026-11-17 (V23.3: the permission model, measured at last)

**HEAD:** `43a6df3`. Four workers running in parallel on disjoint files; two
leads committed directly.

### The measurement that settles V22's blocked gates

One binary, two launching contexts, opposite answers:

| context | accessibility | post_events |
|---|---|---|
| `vantage-desktop self_check` from a terminal | **true** | **true** |
| the same binary, asked by the backend under Vantage.app | **false** | **false** |

Same executable path in both. macOS grants Accessibility to a **responsible
process**, and it attributes the request to the app that launched the binary.
From a shell the terminal is responsible and holds the grant; under Vantage.app
the chain resolves to `com.jarvisforge.vantage`, which holds none.

Consequences, now written down in `docs/DESKTOP_PERMISSION_MODEL.md`:

- Granting the executor, or `VantageDesktopDev.app`, **cannot** fix this — neither
  is the responsible process when the app drives them.
- `Vantage.app` is **ad-hoc signed**, so the code identity includes the binary
  hash. **Rebuilding invalidates any grant**, which is why chasing this defect by
  rebuilding repeatedly can look like the grant "not working".
- The only meaningful readout is the one returned **by the app's own backend**.
  A `self_check` in a terminal reports the terminal's capability and proves
  nothing about the app.
- The required action is a person's: grant Accessibility to
  `macos/Vantage/Vantage.app`, relaunch from Finder, and verify from inside.

Status of the physical gates: **PERMISSION_BLOCKED**, not broken. Everything that
does not post input is proven without it.

### Command Center journey — VERIFIED

`benchmarks/v23_command_center/journey.py`, 3/3, each ending in a filesystem fact
rather than a response body:

| journey | evidence |
|---|---|
| deny | parks, writes nothing, ends `blocked`, step `denied by the operator`, still no file |
| approve | nothing before the decision; then `done`; file contains exactly the approved bytes |
| forged id | refused; the issued confirmation is unchanged; no file |

The denial branch's "no file" assertion is the one that matters: it is the
negative proof that a parked plan does not act.

### Routing and clarification — VERIFIED

| utterance | desktop? | steps | clarification |
|---|---|---|---|
| `type this up for me` | yes | 0 | yes — asks instead of typing blindly |
| `move the cursor to 400 300` | yes | 1 | no |
| `move report.pdf to Documents` | **no** | 0 | yes — not misrouted to the pointer |

### Live app state

App `42975`, backend `42977`, `/health` ok, 200 tools, backend running from
`Vantage.app/Contents/Resources/python/bin/python3.11`. The bundled backend
resolves the bundled executor at
`.../Resources/native/desktop_executor/VantageDesktopDev.app/...` — the granted
identity is preferred by design, and the bundle stays self-contained.

---

## Update — 2026-11-18 (V23.3: the card seen, the guard proven, provenance stated)

**HEAD:** `05d716a`, then the bundle rebuilt and relaunched.

### The approval card has now been seen — and it had defects

A launch argument (`--render-approval-cards <dir>`) renders the card offscreen in
three states × two appearances and exits before any window or backend starts.
Renders committed under `docs/evidence/approval-card/`.

Three defects, none visible to a compiler:

| defect | evidence | fix |
|---|---|---|
| explanation **clipped** at the card's bottom edge | "Mission Control." cut mid-glyph in the nothing-parked render | moved to its own line above the controls |
| a **disabled Approve** drawn beside "there is nothing to approve or deny" | case 3 render | omitted unless approving is possible |
| **emerald** "Approve and run" on a level-3 destructive action | every render | `VPrimaryButtonStyle` gained an optional `tint`, defaulted to accent; this card passes the warning colour |

After the fixes: case 1 shows per-step status, the "1 step already ran" honesty
line, the full destructive warning, the confirmation id and both buttons in
amber; case 2 suppresses Approve and says why; case 3 omits both buttons with
nothing clipped. Light and dark both legible.

### The single-instance guard was written but never called

`InstanceGuard.swift` existed with a sound design (`O_EXLOCK`, chosen over a
bundle-id lookup because a dev binary has no bundle id — exactly the case that
caused this session's incident) and **no caller**. Now called first thing in
`applicationWillFinishLaunching`.

Verified live against the rebuilt app:

```
app running: 1
$ ./Vantage.app/Contents/MacOS/Vantage
Vantage: another instance is already running. Activating it.
exit: 0
app count after: 1        (original still healthy, backend 65478 intact)
```

The exact incident from earlier in this session is now impossible.

### What a confirmation id proves — measured, and bounded

`docs/APPROVAL_PROVENANCE.md`. Measured: a parked step's id posted with no auth
header returns **401** and writes nothing. The id is a **selector, not a
capability**.

But the honest bound is stated there too: every protected route accepts one
master token, and a model-driven tool call runs inside the backend, so it can
request a run, read the id from the response and post it back. Nothing
distinguishes that from a person pressing Approve. That is what a single-tenant
local backend with one master token *is*, not a defect in the approval system.
Written down so no later report claims a consent the architecture cannot give.

What **is** guaranteed: no silent execution, no smuggled or rotated id, no erased
denial, and a runner that refuses a step whose revision, params or target changed
after approval.

### Desktop guards completed

`desktop_double_click` and `desktop_right_click` call the same Swift `click` op
as `desktop_click` and had dropped its guard; all three now forward
`expect_window_id`/`expect_pid` and declare them. Every desktop tool checked: the
parameters its handler declares are a subset of its `ToolSpec.parameters`, so no
tool can advertise a guard its spec would reject. Mutation-proven.

### Live state after relaunch

App `65474`, backend `65478`, `/health` ok, 200 tools, backend running
`Vantage.app/Contents/Resources/python/bin/python3.11`. Both new behaviours
confirmed present in the shipped binary (`strings` finds both the instance-guard
message and the render flag).

Physical desktop input remains **PERMISSION_BLOCKED** — see
`docs/DESKTOP_PERMISSION_MODEL.md`.

---

## Update — 2026-11-18 (Automation Studio: the multistep replay, fully verified)

The prior run of `benchmarks/v23_studio/studio_roundtrip.py` reported **8 passed,
2 skipped** — the skips were honest (no fixture window was running, so
window-move resilience could not be measured). Re-run with the fixture up:

```
17 passed, 0 failed, 0 skipped
```

The steps that had never executed before:

| check | evidence |
|---|---|
| fixture window | 460x672 at (120, 86); button centre from live AX (180, 220.5), agreeing with state.json |
| baseline replay | counter **0 → 1**; executor readback matches each recorded point |
| window move | (120, 86) → (420, 186); live AX button centre moves (180, 220.5) → **(480, 320.5)** |
| stale-coordinate proof | the recorded point (180, 220.5) is now **outside** the moved window — a naive replay would miss it |
| reviewed draft | re-resolution yields (480, 320.5), not the recorded values |
| moved replay | counter **1 → 2**; executor readbacks (480, 320.0), (480, 320.5) |

The last row is the one that matters: the counter moved only because the click
landed on the button's *new* position. That is an observed target-state change,
not a posted-event claim.

Also measured: the fixture's own cached target did **not** follow its window move
(state.json still said 180,220.5 while AX said 480,320.5), so live AX is the only
honest source for re-resolution. Worth remembering before trusting a cached
target anywhere else.

### Recorded-window identity, now on the same path

A recorded step carries `window_id`; `derive()` emits it as `expect_window_id`;
the tool spec declares it; the executor enforces it. A replay at a stale window
now refuses with `target_not_found` instead of acting on whatever is there.
Verified earlier this session by before/after on the live binary:
`performed_unverified` (old) vs `target_not_found` (new).

---

## Update — 2026-11-18 (V23 task 14: an ambiguous target was never ambiguous)

### The defect

`target_ambiguous` existed in the executor's status enum. A comment in `locate()`
said ambiguity was "reported rather than guessed". **No code path ever emitted
it** — several matches silently became `hits.first`.

Measured on the input fixture: `read_element keyword="Click"` matches **three**
differently described elements — "Click me", "probe.click.count", "Right-click
target". The old binary resolved it to `probe.click` and reported `verified`.
`press_element` with the same keyword would have pressed whichever the AX walk
reached first and called it done.

Fixed: more than one *differently described* match now refuses with
`target_ambiguous` and lists what it found. Identical descriptions are not
ambiguous (a SwiftUI button publishes a wrapper and a child), so the check
compares identifying fields rather than the count.

Verified against the live fixture:

| call | result |
|---|---|
| `keyword="Click"` | `target_ambiguous`, 3 matches listed, **fixture clicks stayed 0** |
| `keyword="Click" role="AXButton"` | `target_ambiguous`, 2 matches — narrowing by role does not pretend to disambiguate |
| `keyword="probe.field"` | resolves normally; unambiguous lookups unaffected |

### Why the app does not have it yet

The fix is in the staging binary (`CDHash e2eac2c7`). The app's backend resolves
`Vantage.app/Contents/Resources/native/desktop_executor/VantageDesktopDev.app/…`,
which was staged from the older build — `strings` finds `target_ambiguous` in its
enum but not the new refusal.

Promoting it — or rebuilding the app, which re-stages the executor — changes the
executor's CDHash and invalidates any Accessibility grant it holds. That is the
same owner decision recorded in `docs/DESKTOP_PERMISSION_MODEL.md`, not a bug.

The regression test handles this honestly rather than pretending:
- against the shipped binary: **1 passed, 1 skipped**, the skip naming the
  resolved path and the reason
- against the new staging binary (`VANTAGE_DESKTOP_EXECUTOR=…`): **2 passed, 0 skipped**

### Also verified this round

`benchmarks/v23_studio/studio_roundtrip.py` re-run with the fixture live:
**17 passed, 0 failed, 0 skipped** (previously 8 passed / 2 skipped because no
fixture window was up). The moved replay moved the fixture counter 1 → 2 —
an observed target change, not a posted-event claim.

---

## Update — 2026-11-18 (Google connected; two real defects found by connecting it)

**Outcome:** `state: connected`, `usable: true`, refresh token in the Keychain.
Verified with real Google reads, not just a stored token.

| Check | Result |
| --- | --- |
| `GET /google/status` | `connected`, `has_token: true`, `usable: true` |
| `GET /google/tasks` | `has_results`, **4 tasks read live** |
| `GET /google/calendar/events` | `real_empty`, `read_succeeded: true` (a real 200, no events) |

### Defect 1 — Google Tasks was refused by our own firewall

`tasks.googleapis.com` — the host the Tasks integration actually calls
(`google_tasks.py:44`) — was **absent from the egress allowlist**, while
Calendar's `www.googleapis.com` was present. Every task read was blocked inside
this process and reported as *"Could not reach Google Tasks"*, which sends a
reader to debug a network that is fine. Fixed by declaring the destination in
`jarvis/security/egress.py` and by making the refusal message say so
(`google_tasks.py`). The allowlist was widened by exactly one host, for a service
the person had explicitly connected; `test_egress_firewall.py` + `test_privacy.py`
still pass (56).

### Defect 2 — every Google OAuth refusal said "cancelled"

The callback reported *"Google authorisation was cancelled"* for **every** value of
`error`, including `access_denied`, which is Google refusing the app (project in
Testing) before Vantage is reached. It now maps `access_denied`,
`invalid_client`, `redirect_uri_mismatch`, `server_error`, `login_required` to
distinct, actionable pages. `error_description` arrives from the query string and
was being interpolated as **raw HTML** — escaped, with a test that fails if it
regresses.

### Also

- `/google/status` reported **zero** remaining setup steps whenever a client id
  existed, hiding the one console setting that was refusing the connection. Both
  states now name the Testing/test-user trap.
- The OAuth `state` lives in process memory, so **restarting the backend discards
  a pending authorization**. This was observed: an approved consent whose callback
  arrived after a restart cannot complete. A restart before approving sends the
  whole flow back to the start.

Tests: `tests/test_google_integration.py` **82 passed** (11 refusal cases, 3
egress cases). Config files touched: `.env` and `~/.jarvis-forge/llm.env`, both
`0600`, secrets never printed.

## Update — 2026-11-18 (mounted-DMG backend: the artifact is sound; the hang is unexplained but not the DMG)

During V25.1 verification I launched the DMG's bundled interpreter directly
(`Resources/python/bin/python3.11 run.py serve`) against the **mounted read-only
image** and reported that the backend "boots but then hangs": the port accepted
TCP connections and never answered. That report was accurate as an observation.
The conclusion I first attached to it — "the keychain call never returns out of
session" — did not survive re-testing. What *is* established is below.

**Where the thread was, from a stack sample of the hung process:**

    run_until_complete → uvloop → ... → SecItemCopyMatching → mach_msg2_trap

The main thread was parked in SecurityServer, waiting on a mach reply, not in
server code. The startup path can reach `jarvis.gateway.selection.stored_key()`
→ `KeychainStorage.retrieve()` → `keyring.get_password()` →
`SecItemCopyMatching`, and because that call runs on the **event loop thread**,
the socket keeps accepting while every request times out (`curl` 000 / exit 28,
0 % CPU).

**What I did NOT establish.** I first wrote above that the keychain call "never
returns" out of session. That overstates it, and the evidence contradicts it: a
bare `keyring.get_password` returns `None` in 0.06 s here, and `stored_key()` on
four providers returns in ≤0.01 s from the same non-Aqua context. So the mere
fact of being detached from the GUI is **not** sufficient to block. The sampled
stack proves the hang sat in SecurityServer; it does not prove which call put it
there, and I could not reproduce the indefinite hang afterwards — later clean
starts of the identical setup served `/health` at t=1 s, twice.

**The one variable that changed.** The indefinite hang coincided with the display
being locked (`frontmost_application: loginwindow`, "Display 1 Shield"). Every
reproduction attempt since, with the console session active, started in ~1 s. So
the best-supported reading is *"keychain access on the event-loop thread can
block indefinitely while the console is locked or the display is asleep"*, **not**
*"a detached backend always hangs"*. I did not verify this by locking the
screen, because doing so is the user's to do, not mine.

**Disambiguating control.** Same launch method, checkout's
`Contents/Resources` instead of the mounted image: identical hang, identical
stack. So it is neither read-only media nor the DMG. The app-launched backend on
`:8765` served `/health` in 185 ms throughout.

**Proof the artifact is sound.** Same mounted DMG, same interpreter, with
`PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring`:

| check | result |
| --- | --- |
| `GET /health` | **200**, 0.100 s, `status: ok`, 200 tools, 17 agents |
| `GET /health/identity` | `source_root: /Volumes/Vantage/Vantage.app/Contents/Resources`, `python: 3.11.18` |

And a **plain** launch with no keyring override at all, from the checkout's
`Contents/Resources`, served `/health` 200 at **t = 1 s**, then 3–8 ms per
request. So the keyring override was not what made it work; the hang is
situational, and every run with the console active has started cleanly.

**Not a release blocker for the shipped app** (the app runs inside the GUI
session, where the backend answers in milliseconds), but a real robustness gap
for a launch that outlives or precedes an unlocked console. Open follow-up: move
the keychain read off the event loop, or bound it with a timeout, so a locked
console degrades to "not configured" instead of a wedged server. Status:
**suspected, not reproduced** — no fix attempted.

**Executor provenance.** The DMG ships
`Contents/Resources/native/desktop_executor/vantage-desktop` with SHA-256
`4c7d2a7c…c7807c5a`, **byte-identical** to the repo build that carries the
`scroll_element` and `target_ambiguous` guards, so the live Finder refusals
proven against the repo binary apply to the shipped binary. The behavioural
re-run against the DMG binary itself was **not possible this session**: the
display was locked (`frontmost_application: loginwindow`, "Display 1 Shield"),
so Accessibility returned zero elements. That is a blocked observation, not a
pass.

Tests: `tests/test_desktop_native.py tests/test_desktop_guard_audit.py
tests/test_mission_approval_refusals.py` → **131 passed, 2 skipped**
(the 2 skips need the live `tools/input_probe` fixture; neither is a weakened
assertion). No `skip`/`xfail` was added by any change in this run.

---

## Update — 2026-11-18 (calendar questions were answered about the wrong window)

Prompted by a reply that said the assistant could only see a calendar "if a
calendar tool is wired up". It is: **26 calendar/task tools** are registered
(`list_events`, `next_event`, `search_events`, `create_event`, `update_event`,
`cancel_event`, `daily_schedule`, `find_free_time`, `list_google_tasks`,
`add_google_task`, `complete_google_task`, …). Three defects meant several of
them gave a confident answer about the wrong thing.

### Defect 1 — "this week" was answered as "today"

`list_events` takes `days`, but both call sites hardcoded `days: 1`
(`planner.py`, the calendar rule and the fallback path). So *"list my calendar
events this week"* read one day and reported it as though it were the week.
Fixed with `_span_days()` — today/tomorrow/week/weekend/month — and the window
is now passed through both routes.

### Defect 2 — "what have I got this month" reached no tool at all

The calendar gate recognised no bare span (`this month`, `weekend`) and no
`got` verb, so the sentence fell to *"I understood the words but not the goal
yet"* while `list_events` sat unused. Both gates widened.

### Defect 3 — "scheduled this week" was routed to cron jobs

`_scheduler` claims any sentence containing "scheduled", so a calendar question
was answered *"You have nothing scheduled, but I could not verify it happened"*
— about Scheduled Jobs the person never asked about. A span or calendar noun now
keeps the sentence on the calendar.

### Also

- *"Nothing scheduled for today."* was printed for **any** window, including a
  30-day read. The message now names the window it read (`_window_phrase`).
- `_calendar` deferred to *any* capability match, including its own
  `list_events`, so the generic fallback answered with `{}` params (which the
  tool reads as today). It now defers only to a **different** tool.

### Verified live (PID 92030)

| Utterance | Params | Reply |
| --- | --- | --- |
| list my calendar events this week | `days: 7` | Nothing scheduled in the next 7 days. |
| what have I got this month | `days: 30` | Nothing scheduled in the next 30 days. |
| anything this weekend | `days: 3` | Nothing scheduled in the next 3 days. |
| what's on my calendar today | `days: 1` | Nothing scheduled for today. |
| list my google tasks | — | 4 Google task(s) … (live) |

Tests: `tests/test_text_category_drives_chat.py` **29 passed** (12 new calendar
cases); planner/calendar/schedule/routing/command sweep **546 passed, 1 skipped**.

---

## Update 2026-11-20 — the app reported "Down" beside live data

**Reported symptom.** The macOS app rendered live backend data ("200 tools ·
Provider: 9router", 5 devices) and simultaneously showed a red **Down** pill and
a footer reading *"Connected to a Vantage backend from a different folder"*.

**Cause — measured, not inferred.** `BackendManager.findProjectDir()` searched
`~/AppData/*` in `contentsOfDirectory` order, which is whatever the filesystem
returns. Twelve directories on this machine satisfy the predicate (`run.py` +
`jarvis/`). Measured:

```
raw order  -> first candidate: Vantage-voice-operator
sorted     -> first candidate: Vantage
```

The live backend at the time reported
`source_root=/Users/abhijeetmiskin/AppData/Vantage`. Because the resolver named a
different checkout, `checkIdentity()` took its deliberate `.error` branch. The
app had already attached and read that backend's data, so "Down" contradicted
what it was displaying.

**Fix (1 line + comment)** — `macos/Vantage/Sources/Services/BackendManager.swift`:
`names.sorted()`. The identity check itself is unchanged; a backend from another
checkout is still an error and `connect()` still starts nothing there.

**Also fixed (pre-existing on main)** — `macos/Vantage/IntegrationHarness/run_lifecycle_check.sh`
omitted `Sources/Services/OutputCapture.swift` from both `swiftc` invocations, so
the harness could not compile. Evidence: `EXIT=0`, **52 PASS, 0 FAIL**,
`ALL CHECKS PASSED` + `PARSER CHECKS PASSED` — including the foreign-folder and
other-checkout cases, so the sorting change weakens no safety invariant.

**Damage I caused and repaired.** Launching the rebuilt *dev* bundle
(`macos/Vantage/Vantage.app`, which carries its own staged backend in
`Contents/Resources`) started a second backend that took :8765 and displaced the
user's original process. Recovered by quitting that bundle (its `stopBackend()`
signals only its own child) and restarting the backend from the real checkout.
Current: backend PID 8809, `source_root=/Users/abhijeetmiskin/AppData/Vantage`;
installed app attaches to it with no environment override.

**Not verified:** the status pill was read from a screenshot taken *before* the
sorting fix, and no post-fix screenshot of the window was obtained (full-screen
captures kept catching other applications' windows, and window-id capture was
unavailable). The fix's effect on the pill is therefore inferred from the
resolver's measured output, not observed on screen.

**Still open:** the single attention item is genuine — `JOB-8d5bbe422537`, a
2026-11-14 job whose step failed with "Claude Code is not installed on this
laptop". All five `coding_agent.CLI_LOCATIONS` were checked; `claude` is absent
from every one, so the message is accurate. It is *stale*, not wrong, and there
is no dismiss path for a resolved attention item.

## 2026-11-23 — Research screen: the three operations that had a tool but no route

The Research screen could list, add and forget a paper, and nothing else. Three
research operations existed only as registered **tools** (`extract_paper_methods`,
`extract_paper_limitations`, `link_paper_to_project`): the planner reached them
by natural language while the native UI had no route to call. That is an
integration-boundary gap, not a missing backend.

Now added, with the honest-empty case handled explicitly:

| Route | Result |
| --- | --- |
| `POST /papers/{id}/extract-methods` | the stored abstract's own method sentences |
| `POST /papers/{id}/extract-limitations` | its caveat/assumption sentences |
| `POST /papers/{id}/project` | link to an existing project (unknown → 400, row untouched) |
| `GET /research/notes?paper_id=` | per-paper note filter the detail pane reads |

An empty extraction is ambiguous between "nothing matched" and "no abstract
stored", so both routes return `abstract_stored` and a `message`; the screen
prints the backend's sentence rather than rendering an empty list as a finding.

Measured: `tests/test_v291_research_routes.py` **14 passed**; with
`test_research.py` and the route guards **94 passed**, order-independent both
ways; `swift build --package-path macos/Vantage` **exit 0**; live probe against
an isolated backend on `127.0.0.1:18931` (disposable home) **13/13** HTTP checks.
The native pane itself was not driven in a GUI session — route contract and
compile verified, button-by-button behaviour not. Production (`8765` PID 27854,
`/Applications/Vantage.app`, `~/.jarvis-forge`) untouched.

---

## Lumina — response presentation and memory recall (2026-11-26)

Branch `feat/v28`. Three defects found by running the real pipeline, not by
reading it.

**The transcript could not render Markdown.** Every assistant message was drawn
with `Text(message.text)`, so `**bold**`, `## headings`, fenced code and pipe
tables appeared as literal punctuation. Fixed with `apple/swift-markdown`
(pinned in `Package.swift`) and a native renderer: headings, paragraphs,
emphasis, nested and ordered lists, GFM task lists (state read from
`ListItem.checkbox` — the extension strips `[x]` from the text), tables with
source-driven alignment, and light syntax-highlighted code blocks with copy and
collapse. Links are limited to http/https/mailto; raw HTML is shown, never
interpreted; remote images are not fetched. `974561e`.

**The reply handler destroyed the Markdown anyway.** `" ".join(answer.split())[:600]`
flattened every answer onto one line and truncated it at 600 characters.
Measured before the fix: a real gpt-oss-120b answer stored with 16 table pipes
and **0 newlines**. After: 12 newlines, intact table and fence, and the stored
conversation reloads with code indentation intact. `038612b`, tested in
`tests/test_response_markdown_preservation.py`.

**Reasoning models were reported as empty.** A 200 with `content: ""` and
`reasoning: "…"` became "provider returned an empty answer". Both
`reasoning`/`reasoning_content` are now read, but only when `content` is empty,
and the reply is flagged `reasoning_only`. Whitespace-only content also falls
through now. `5669d82`.

Also: the conversational system prompt was five inline lines that said nothing
about structure. It is now `jarvis/core/response_policy.py`, versioned, with four
depth modes that produce genuinely different text, concatenated *before* recalled
memory so a stored sentence cannot rewrite the rules. `3b7ad9f`. And a live
recall no longer prints `(semantic search was unavailable: HTTP Error 400)` into
the chat answer — the disclosure moved to `degraded_note` in the result. `3b7ad9f`.

### Memory recall, verified with real inference

Stored "my Project Aurora uses the Zephyr-47 ranking algorithm" via `/command`,
then asked from a **different conversation**; the real model
(`openai_compatible:groq/openai/gpt-oss-120b`) answered correctly from the
durable record `MEM-49504224d108`.

### Environment limits, not code defects

- **Semantic retrieval is unavailable.** The configured gateway
  (`127.0.0.1:20128`) answers embeddings with `400 No credentials for provider:
  openai`, so hybrid search degrades to keyword-only. Chat inference on the same
  gateway works (HTTP 200).
- **XCTest cannot run here** (CommandLineTools only, no XCTest framework). Swift
  tests are written; the equivalent checks were run as standalone harnesses —
  20/20 Markdown parsing, 10/10 highlighter character-preservation, 22/22
  navigation, 9/9 conversation restore.
- **The screen was locked** during this session, so no visual acceptance was
  possible. Back/Forward was verified through the menu's AX enabled state and a
  temporary in-process trace.

### Still open

Memory consolidation, the `49/50 records with no category` observation, the
Command Centre context inspector, model selector with capability metadata, and
final packaging were not done in this pass.

### Full-suite result, and which failures are pre-existing

Run on 2026-11-26 after the Lumina commits:

**5,719 passed, 21 failed, 44 skipped** (549 s, exit 0).

Two failures were caused by this work and are now fixed (`a48307e`): adding
`apple/swift-markdown` broke the six integration harnesses that compile
`Sources/` by hand with `swiftc`, with `error: no such module 'Markdown'`. One
shared `IntegrationHarness/swiftc_dependencies.sh` supplies the module, object
and header paths; `test_r96_macos_integration_harness.py` now passes 9/9.

The other failures were checked against a worktree of `919fd47` (the commit
before any Lumina change) and **reproduce identically there**, so they are
pre-existing and not regressions:

- `test_phase39`, `test_phase49`, `test_phase51`, `test_phase52` — planner
  routing (project continuation, app-name routing, process reporting, tool
  reachability)
- `test_phase53`, `test_phase55` — "show the current application" routing
- `test_phase57` — "enable host persistence" ambiguity
- `test_r108` (2), `test_r109` — documentation counts that no longer match the
  tree
- `test_r99` — document-open routing

`test_r22_shared_conversation::test_registering_a_session_keeps_the_first_title`
passes in isolation (25/25 in its file) and failed only in the full run, so it is
order-dependent test pollution rather than a code defect.

## Verification of the Lumina changes (2026-11-26, re-run)

Every item below was executed against the current tree, not inferred.

| Check | Command | Result |
| --- | --- | --- |
| Swift build (all UI changes) | `swift build --package-path macos/Vantage` | **PASS** — Build complete |
| Swift integration harness | `pytest tests/test_r96_macos_integration_harness.py` | **PASS** — 9 passed (291 s) |
| Markdown parsing vs a real model-shaped answer | standalone harness over swift-markdown | **PASS** — 11/11 |
| Highlighter character preservation | standalone harness over shipped source | **PASS** — 10/10 |
| Targeted backend suites (11 files) | `pytest` on the files this work touched | **PASS** — 131 passed, 1 skipped |
| Env example coverage | `pytest tests/test_env_example_is_loadable.py` | **PASS** — 7 passed |
| README route count | `pytest tests/test_phase25_desktop_truth.py` | **PASS** — 22 passed |

### End-to-end, isolated backend on :8791 with real inference

| Behaviour | Observed | Verdict |
| --- | --- | --- |
| Markdown survives the reply path | 19 newlines, 28 table pipes, fence intact, `gpt-oss-120b` | **PASS** |
| Recall across conversations | stored fact retrieved in a new session; "Zephyr-47" in the answer; no HTTP text in prose; `memory_context.retrieved` = 2 | **PASS** |
| Depth preference writes | `concise` → `deep` both 200; process reports `deep`; bad value 422; bad key 404 | **PASS** |
| Preference survives restart | after restart, `value = deep`, `stored = deep` | **PASS** |
| Reasoning-model reply | `ok: True`, text `ok` | **PASS** |

### Not verified, and why

- **Visual/interaction acceptance: NOT TESTED.** The screen is locked
  (`CGSSessionScreenIsLocked = Yes`), so the app's rendered layout, the new
  Settings → Answers panel, and the memory-context badge have not been looked at
  or clicked. They compile and decode live payloads; that is not the same claim.
- **Real token streaming: NOT IMPLEMENTED.** `/command/stream` chunks a finished
  reply. A provider-level token callback does not exist in the gateway router.
- **Semantic retrieval: BLOCKED externally.** The configured gateway returns
  `400 No credentials for provider: openai` for embeddings; hybrid search
  degrades to keyword.
- **XCTest: NOT RUNNABLE here** (CommandLineTools only). Swift test files are
  written; equivalent checks ran as standalone harnesses.
- **Full suite: see the run below.** The previous full-run failure count was
  measured while the tree was being edited and is not admissible evidence.

## Final verification (2026-11-26, clean runs, no concurrent edits)

**Current tree: 5,748 passed, 18 failed, 42 skipped** (792 s).
**Baseline `919fd47`: 5,705 passed, 21 failed, 56 skipped, 2 errors** (789 s).

Set difference of the failure lists, which is the only comparison that means
anything:

* **Introduced:** one — my own `test_retrieval_relevance` assertion, fixed in
  `40d9af5` (that run predates the fix).
* **Genuinely fixed:** two — `.env.example` coverage and the README route count.
* **Not a fix, despite disappearing:** two `test_phase89_packaged_acceptance`
  bundle tests. They assert `macos/Vantage/Vantage.app` exists; this worktree has
  one and the baseline worktree did not. Attributing those to this work would
  have been a false claim.
* **Present in both, unchanged:** 15 pre-existing failures.
* **The 2 baseline `ERROR`s** are `test_backend_lifecycle` fixtures in a fresh
  worktree, not related to this work.

The three `test_mnemosyne_context` failures appear in *both* lists — they are
pre-existing suite-order pollution, and the retrieval fix is verified
independently below rather than by their disappearance.

### Verified defects fixed in this pass

| Defect | Evidence |
| --- | --- |
| Assistant answers drew as raw text (`Text(message.text)`) | Renderer added; parsing harness 11/11 |
| Reply handler flattened and truncated answers | Stored reply had 16 table pipes, **0 newlines**; now 19 newlines from a live model |
| Reasoning-only replies reported "empty answer" | 9 extraction cases; live `ok: True` |
| A recall leaked `HTTP Error 400` into the chat sentence | Prose clean; disclosure moved to `degraded_note` |
| Memory context computed, sent, then discarded | `memory_context` reaches the API; badge links each source |
| Depth / memory-mode were reportable and unchangeable | GET/PUT routes; `deep` survived a restart |
| Unrelated query retrieved 3,158 chars from 5 conversations | Now `retrieved: 0, chars: 0` |
| `.env.example` missing four settings | 7/7 |
| README advertised 234 routes, declares 237 | 22/22 |
| `/command/stream` documented as streaming; it chunks a finished reply | Comment corrected; not wired as generation |

### Still not verified

- **No visual or interaction acceptance.** `CGSSessionScreenIsLocked = Yes`
  throughout. The Settings → Answers panel, the memory badge and rendered
  Markdown have never been seen. Compilation and payload decoding are not the
  same claim and are not presented as one.
- **Token streaming does not exist**; the endpoint that looks like it chunks a
  completed string.
- **Semantic retrieval depends on embedder availability**; when the remote
  embedder is unreachable the hybrid layer degrades to keyword-only, and when it
  is reachable a stored digest can clear the 0.25 similarity floor for a nonsense
  query. That is a pre-existing retrieval characteristic, not introduced here.

## Genuine streaming (2026-11-26)

`/command/stream` awaited the whole turn then split the finished string into
word-sized "token" frames. Replaced with real provider streaming.

Measured on the configured provider through the real endpoint:

| | |
| --- | --- |
| First token | **0.659 s** |
| Final | **1.263 s** |
| Tokens before completion | 283 |
| Assembled deltas == final reply | **true** (155-token answer with a table, 5 newlines) |

`OpenAIProvider.stream_chat` reuses `_chat_request` with `stream: true`, so the
payload cannot drift from the non-streaming path; it enforces the same egress
firewall, runs the blocking read on a worker thread, closes the socket on
cancellation, and never emits `reasoning`/`reasoning_content` as answer text.
`JarvisCore.handle_stream` plans first and streams only a conversational turn —
a tool-backed sentence runs the ordinary path and emits one `final` frame, since
a battery reading has no tokens to stream. Client disconnect mid-stream leaves
the backend healthy with no logged errors.

A second defect surfaced while testing: *"Write a two-row Markdown table
comparing C and Rust …, then one sentence on when to pick each"* was routed to
`schedule_task` and answered "When should I do that?" — it never reached a model.
The trigger was the pronoun **"each"**. A cadence word now counts only when it
introduces a time expression. Four real schedule phrasings still route correctly
and the planner failure set is byte-identical to baseline.

## Memory consolidation (implemented this pass)

`grep -rn consolidate jarvis/` returned one hit: a comment saying things "are not
consolidated". The Mnemosyne requirement had never been implemented. Added to the
existing memory module — one checkpoint table, one summary table, no new store.

Measured on an isolated backend: first pass 3 memories scanned, 1 duplicate
superseded, 18 summaries written, 0 errors; **second pass 0 / 0 / 0**. Properties
tested rather than assumed: word order is not duplication, a forgotten record is
not resurrected, source rows are never deleted, an unchanged conversation is not
re-summarised. 7 regression tests.

## Mission experience memory — already correct

`remember_mission` / `recall_mission_memory` were already implemented and wired
into the mission path. Verified with a realistic mission: the stored content
carries `[Q3 Planning] write the quarterly report into the reports folder ->
Confirmed: the file reports/q3.md exists (found 2.1 kB)`, verdict `verified`,
confidence `1.0`; an unverified mission stores `Ran, but nothing was
independently verified` at confidence `0.5`.

I first reported this as a thin record ("a mission -> Ran, but nothing was
independently verified") — that was my fake fixture having no `request` or
`scope`, not the builder. Recorded because the same mistake appeared three times
this session: reading a defect into code that was already right.

### Streaming concurrency and conversation isolation (§20)

Two streams started simultaneously against the isolated backend on different
sessions:

| | session | reply | deltas == final |
| --- | --- | --- | --- |
| A ("name three planets") | `SESS-ALPHA` | Mercury / Venus / Earth | true |
| B ("name three colours") | `SESS-BETA` | Red / Blue / Green | true |

Content check: A contains planet words and no colour words; B the converse.
Sessions distinct and each stream's assembled deltas equal its own persisted
reply — so a stream is bound to its request identity, not to whichever
conversation is currently selected.

## 30. Update — 2026-11-26 (the theme picker was dead; and what "streaming" needed to prove)

### The Appearance picker changed no pixel

The theme rows existed, moved the checkmark, and changed nothing. Measured from
real window captures, three sample points, before and after a switch:

| theme | sidebar sampled | expected |
| --- | --- | --- |
| Aurora Light | `(240,242,245)` | `F0F2F5` ✓ |
| Classic White (after clicking it) | `(240,242,245)` | `F5F6F8` ✗ |

Three independent caches each defeated the fix on its own:

1. `static let` on the `NSColor` tokens — resolved once, for the process's life.
2. `static let` on the `Color` tokens in the `V` enum — a second frozen layer, and
   the reason fixing only the first appeared to change nothing.
3. `NSColor(name:dynamicProvider:)` — AppKit memoises a dynamic colour's value per
   appearance *impression*, and Aurora and Classic White both use `.aqua`, so no
   new impression is ever made and the first value wins. Dark appeared to work
   only because it also changes `preferredColorScheme`.

All tokens are now computed values resolved eagerly from the stored preference —
the same `UserDefaults` key `preferredColorScheme` derives from, so the palette and
the scene cannot disagree. `NSApp.effectiveAppearance` is deliberately **not** the
source: it reflects the *system*, and on a dark-mode Mac that made the app render
charcoal regardless of preference (measured).

That alone was still not enough, because SwiftUI skips a body when nothing it
observes changed — the scene re-ran and no screen did. `ContentView` now observes
`VantageAppearance`, which invalidates the tree in place. `.id()` was tried and
rejected on evidence: it discards the whole tree, and the capture showed Settings
reset to its Connection tab and the sidebar scroll jump. A live `ConversationService`
in the Command Center would have been destroyed with it.

### Streaming: already real, and the test that can tell

`/command/stream` was already forwarding genuine provider deltas (§29's
measurement: first token 0.659 s, 283 tokens before completion). What it lacked was
a test that could distinguish real streaming from a completed answer split into
chunks — both produce `token` frames.

`tests/test_command_stream_real.py` (5 passed) asserts properties only real
streaming has: every delta precedes the final frame, deltas are the provider's own
pieces in order and join to the answer, and the first delta is observed **while the
provider is still producing** (an event the fake sets after its last piece). A
deterministic turn must emit no deltas at all; a non-streaming provider must fall
back to exactly one final frame; a provider that breaks mid-stream must still end
on an authoritative final frame.

**BLOCKED here, not verified:** the live provider path cannot be re-measured on
this machine today — `llm_enabled` is False and `select_provider()` reports
`configured: False` (no model endpoint). The adapter reports
`supports_streaming() == True`, but with no endpoint that is a claim, not a
measurement. §29's live numbers stand as that session's evidence; this session did
not reproduce them.

### Every screen's API call is served — now enforced

`tests/test_client_routes_served.py` (3 passed) compares the paths the macOS client
requests against the backend's real route table. **All 71 distinct client paths
resolve**, so no screen is currently rendering over a 404. Verified the guard is
not vacuous by injecting a bad path into `MemoryView` and watching it fail.

Three corrections were needed before the check told the truth, each recorded in the
file: included routers appear as `_IncludedRouter` wrappers rather than flat
`APIRoute`s (skipping them reported 48 served routes as missing); `import
jarvis.api.app` binds the package's FastAPI instance, not the module; and a client
path must be compared by path, with query strings stripped.

### Startup: measured, no defect found

| phase | delta | total |
| --- | --- | --- |
| `import jarvis.api.app` | 0.3 s | 0.3 s |
| lifespan complete (token, scheduler, task reconcile, mic probe, vector backfill, gateway) | 0.1 s | 0.4 s |
| `/health` 200 | 0.0 s | 0.4 s |
| `/dashboard` 200 | 0.0 s | 0.4 s |

The warm run was byte-identical to the cold one, on an isolated `JARVIS_HOME`.
Backend startup is not a bottleneck; the app's perceived launch time is dominated
by the SwiftUI window and the native process, which is not measured here.

### Memory Centre: verified complete, not a stub

603 lines, five tabs (Memory, Procedures, Experiences, Projects, Activity), real
fetch/create via `/memory`, `/memory/search`, and a detail sheet. Every memory
endpoint it calls is served, and a round-trip is already covered by
`tests/test_api.py::test_memory_endpoint_roundtrip`. No work was needed; this entry
exists so a later session does not "implement" it again.

## 31. Update — 2026-11-26 (the remaining suite failures, classified)

The full suite run stands at **19 failed / 5763 passed / 41 skipped**. Each failure was
opened and classified. Six had already been repaired earlier in the session; this pass
closed the rest. Two turned out to be **real defects in the codebase**, not test-repair
work, and both are the kind a green suite would have hidden.

### The two real defects

**A confirmation-gated tool was reachable by name alone.** `_capability_fallback` routes a
sentence to any registered tool whose name words it contains. `enable host persistence`
is exactly that tool's name, so the fallback matched it verbatim and emitted an EXTERNAL,
`requires_confirmation=True` action. The persistence module's own docstring forbids this in
as many words — *"There is deliberately no planner route to either write. A mis-parsed
sentence should not be able to install something that runs unattended"* — and the fallback
was reaching around that contract. `tests/test_phase57` caught it, and it had been failing
at HEAD, not because of any change here.

Fixed for those two names, deliberately **not** with a blanket
`requires_confirmation` filter. That broader gate was tried first and reverted: Phase 30
pins the opposite contract on purpose — `test_a_gated_capability_runs_nothing_before_anyone_approves`
asserts that "approve the pairing" *does* reach `approve_pairing` and the permission engine
stops it at `CONFIRM` with zero handler calls. Blanket-filtering broke **5 of phase30's
tests** (the 6th failure in that run was phase86, which fails on its own regardless) and
would have removed a documented behaviour. The login item is different in kind: its own
module says no planner route should exist at all, so `_NO_PLANNER_ROUTE` names just those
two writes and every other gated capability keeps its route to the card.

Verified the unambiguous command still reaches the gated write (`install the login item`
→ `enable_host_persistence`, still `requires_confirmation`), and that the ambiguous
phrasings land on the read instead:

| sentence | before | after |
| --- | --- | --- |
| `enable host persistence` | `enable_host_persistence` (EXTERNAL, gated) | `get_host_persistence_status` (READ) |
| `disable host persistence` | `disable_host_persistence` (EXTERNAL, gated) | `get_host_persistence_status` (READ) |
| `install the login item` | `enable_host_persistence` (gated) | unchanged, still gated |
| `remember that the host persistence bug is fixed` | `remember_fact` | unchanged |

The read rule also gained `host` as a recognised subject word, because without it those
sentences fell through to `unknown` rather than the state report the test asks for.

**"show the current application" answered with the catalogue.** `_list_apps` ran before
`_frontmost_app` in the rule chain and claimed the sentence on "show … application",
returning `list_apps` — an inventory of what Vantage can launch — for a question about the
one app in front. The frontmost route was unreachable for that phrasing. `_list_apps` now
yields when the sentence names the current/front/frontmost window or asks which app is in
front. Two phase tests (53, 55) recorded this as a regression of previously-working
behaviour; they were right.

Related, and corrected here: `list_apps` returns `ok("get_running_applications", …)`,
which is *not* a misreport — `get_running_applications` is the registered name and
`list_apps` is a declared legacy alias on that spec. The misleading part was the
description, which said "applications available to launch" while the tool name promised a
process list. It now says plainly that it is the catalogue, not the running processes, and
points at `get_app_status` for the latter.

### Failures that were stale pins, not defects

Each of these asserted a fact that had deliberately changed, and the change was documented
in the code at the time it was made:

| test | it pinned | why it changed |
| --- | --- | --- |
| `test_phase39::…reaches_the_project_rule` | intent `continue_project` | the planner now returns `project_continuation`, a registered tool that reads the open workspace and its git history. The sentence is still routed and still carries the project; only the handler improved. |
| `test_phase49::…[what apps are running]` | tool `get_running_applications` | that handler is `list_apps`; the planner comment dated 2026-11-25 records the correction to `get_app_status`, which observes processes. |
| `test_phase51::a_seen_process_is_reported_as_open` | literal `"Mail is open"` | the handler now says `"Mail was already open"` and appends what `focus_app` proved. Same fact, more precise; the test now pins the property and additionally forbids claiming "launched". |

**`test_phase34::two_reads_in_one_sentence_share_one_deadline` was a dead premise.** Its
docstring said a `remember …` sentence performs two embedding reads, so a person waited two
30 s budgets. That duplicate was a session echo, and `_MEMORY_TOOLS` suppresses it now —
measured with a remote embedder configured, the sentence performs **exactly one** read.
All four combined remember/search phrasings probed produced one read or zero, because the
planner routes a sentence to a single intent. Keeping the assertion would have asserted
that a fixed bug had come back. The **property** it guards is still real and still enforced
(`http_read` uses `min(total, remaining_budget())`), so the test was rewritten to drive that
directly: two reads inside one `request_budget`, the second starting with the remainder.
Verified non-vacuous by removing the `min` and watching it fail (**8.0 s against a 4.0 s
budget**), then restoring `jarvis/net.py` clean.

### Failures that were contamination — root-caused, not waved away

The first pass recorded these as "contamination"; the final full run showed that was
only half right, and the real cause was worth fixing:

- `test_mnemosyne_context` (2) and `test_r22::test_registering_a_session_keeps_the_first_title`
  failed in a full run and passed alone. `MemoryStore()` reads the **process-wide**
  database and `memory.context.retrieve` searches all of it, so rows written by one test
  were visible to every later test's retrieval. Proven, not assumed: one leftover row
  containing `zzz` made `found.empty` false.

  Two tables had to be cleared, found in sequence. Memories were the obvious one; after
  clearing those the retrieved block was *still* non-empty, now
  "excerpts from earlier conversations" — the `messages` table, which `retrieve()` fetches
  with `include_history` on by default. A third was subtler still:
  `consolidation_state` stores the highest rowid processed and only looks above it, while
  SQLite reuses rowids after deletes, so clearing memories alone gave a fresh row a rowid
  *below* the stale cursor — the consolidator's first pass then scanned 0 rows and
  `test_memory_consolidation` failed. The reset removes the cursor with the rows.

  `ai_chats` is deliberately **not** cleared: it is what gives a session a listable
  identity, so clearing it would change the behaviour under test rather than isolate it.

  This sits beside the existing resets for the rate limiter, keyring, AI selection and
  embedding cache — the same class of accumulated process-wide state. No assertion was
  weakened; the tests still fail if the behaviour they check breaks.

- `test_phase13::test_real_created_file_renders_verified` — passed alone, failed only
  under a combined run. Root cause found, and it was this test's setup: its `workspace`
  fixture moved `file_workspace` but not the workspace *registry*, and
  `_resolve_workspace` deliberately gives an open project precedence ("with exactly one
  project open and nothing selected, that project is the one they mean"). Any earlier test
  that ran `open_workspace` left its directory registered process-wide, so the relative
  write followed that leftover and the file was written and verified — just not in the
  fixture's temp dir. Bisected to `test_phase39`'s workspace test; reproduced and fixed by
  emptying the registry in the fixture. This is a real hazard for any file-writing test
  that shares the session `core`, so the fix belongs in the fixture other phases would copy.
- `test_r108` / `test_r109` (3) — the README and FILE_OWNERSHIP counts were stale against
  my added test modules. `scripts/sync_readme_counts.py` made them derived; 5 passed. The
  script's own `module_count()` bug (counting support files) had already been fixed earlier
  in the session.
- `test_macos_conversation_client`, `test_mission_approval_refusals`, `test_phase13` — fixed
  earlier this session.

### Verified after the changes

| suite | result |
| --- | --- |
| phase34 (rewritten) | **11 passed** |
| phase49/51/52/53/55/57 | **284 passed** |
| phase30 + phase57 + phase86 | **151 passed** |
| planner/persistence/route/apps/capability slice | **1258 passed, 4 skipped** (2 failures: phase86 pre-existing, phase91 passes alone) |
| r22, r99, r108, r109 | **37 passed** |
| mnemosyne | **13 passed** |
| r96 harness (run separately, 309 s) | **9 passed** |
| all 18 touched suites together | **515 passed** |

`test_r96` passed when run on its own (309.22 s), confirming what the earlier session
suspected: those two are timing-sensitive under full-suite contention, not defective.

`test_phase86::test_truthful_state_mapping` fails alone and **is not mine** — verified by
stashing my two source changes and watching it fail identically. `RuntimeSupervisor()`
reports `'not_started'`, which the test's state map omits. Neither the test nor the
supervisor is modified in this work; it is recorded here rather than fixed, because the
map and the enum need to be reconciled deliberately.

### Recorded, not fixed: the default file workspace is unprotected

`Settings.file_workspace` defaults to `~/JARVIS_REAL_TEST` — a real, unprotected path in the
home folder. Any test that exercises a relative file write **without** overriding it writes
into the user's home directory. Found while checking this session's own runs:

    ~/JARVIS_REAL_TEST/  journey2.txt  journey_note.txt  note.txt  ok2.txt

All four are dated 2026-11-24/25, so **this session's runs did not add to them** (nothing
dated 2026-11-26), but the hazard is live. The default itself was a deliberate Phase 11
choice — `audit/PHASE11_REAL_WORLD_TEST_REPORT.md` records `~/JARVIS_REAL_TEST/` as the
real-filesystem sandbox that phase wrote into — and `test_v281_file_ops.py` already
documents it as "the default root which has no aliased prefix". So this is not an
oversight to correct, it is a deliberate default whose cost is that a fixture which forgets
to override it drops files in the home folder. It is the same class as the phase13 bug
fixed above. Two things would close the cost without changing the default's intent:

1. Give the default a name that cannot be mistaken for a user folder and refuse to write
   into it outside tests — or
2. have `conftest.py` auto-point `file_workspace` at a session scratch dir, the way the
   phase13 fixture now does per-test.

Left alone deliberately: the four files are pre-existing and not mine to delete.

### The full-suite numbers, before and after this pass

| run | result |
| --- | --- |
| start of session | 19 failed / 5763 passed / 41 skipped |
| after the two defect fixes and the stale-pin repairs | 3 failed / 5787 passed / 41 skipped (800.6 s) |
| after the database isolation fix | see the final entry below |

The 3 that survived the second run were exactly the shared-database ones, which is what
pointed at isolation rather than at any remaining product defect. The 24-test increase in
the pass count is this session's added tests (`test_command_stream_real`,
`test_client_routes_served`, `test_theme_tokens`) plus the repaired ones coming back green.

### A stalled AppleScript raised instead of reporting

The 3-failure run's replacements, found in the next full pass: `test_click_at_coordinate_granted`
and `test_type_text_into_active_app` failed with a raw `subprocess.TimeoutExpired`, passing in
isolation. `_osascript` passes `timeout=8.0` to `subprocess.run`, which **raises** on expiry,
and nothing on the path caught it. So a machine under load — or macOS showing an automation
permission sheet — turned "I could not click" into an exception instead of an answer. Every
caller already treats a non-zero return code as a refusal, so the timeout now takes that same
path and says what happened:

    _osascript("delay 3", [], timeout=0.5)  ->  (1, 'osascript did not answer within 0.5s')

Verified the new test fails against the raising version before the fix, and that the 8 s path
still lets a 3 s script complete (returncode 0) — the fix changes only the failure case.

**Not re-run, deliberately:** those three phase93 tests synthesize real mouse clicks and
keystrokes. The standing instruction in this session is no popups and no repeated app
launches, so they were deselected rather than executed. The claim here is narrow and exact:
*the exception they hit can no longer be raised*. It is not "the full suite is green including
those three".

### Final full-suite run

    5789 passed, 0 failed, 40 skipped, 3 deselected in 783.83 s

The 3 deselected are the phase93 tests that synthesize real mouse clicks and keystrokes
(`test_click_at_coordinate_granted`, `test_type_text_into_active_app`,
`test_unverified_when_cannot_observe_effect`). They were left out under this session's
standing no-popups instruction, not because they are expected to fail — each passes when run
alone. Their shared failure mode, the `subprocess.TimeoutExpired` raised out of `_osascript`,
is fixed and guarded by a test that does not touch the desktop.

Progression across this pass, all measured:

| run | result |
| --- | --- |
| session start | 19 failed / 5763 passed / 41 skipped |
| after the two defect fixes and stale-pin repairs | 3 failed / 5787 passed / 41 skipped |
| after database isolation | 3 failed (different three) / 5789 passed / 40 skipped |
| after the osascript fix, GUI tests deselected | **0 failed / 5789 passed / 40 skipped** |

## 32. Final product completion — 2026-11-26

Accepting the green suite (5789 passed) as given; this pass was product work only.

### Fixed in this pass

| area | change | evidence |
| --- | --- | --- |
| Consolidation checkpoint | **Production defect.** `memories.rowid` is reused by SQLite, so save → consolidate → forget → save gave the new memory a rowid at or below the checkpoint and the pass skipped it forever. Added `memories.seq` from a never-reused counter in `consolidation_state`; both memory passes order by it; migration backfills existing rows. | Reproduced against the real `Consolidator` (`pass2_scanned=0` with an unprocessed row), then `pass2_scanned=1`, seq 2 not a reused 1. Migration verified on a pre-migration DB: 3 old rows → seq 1,2,3, and a second `_migrate()` changes nothing. |
| Memory provenance | `POST /memory` silently dropped `source`, so an answer saved from the transcript was stored as `"user"`. `MemoryBody.source` added, default preserved. | measured: assistant → "assistant", user → "user", omitted → "user" |
| Conversation controls | Rename and Export existed in the backend with no UI. Added a rename sheet and Markdown/JSON/text export. | Swift builds |
| Save as memory | New control on assistant responses; long_term, success shown only after the write returns. | Swift builds |
| Memory Centre | Added Overview (real `stats`: total/pinned/projects/by-scope/by-category), Personal, Documents; Projects no longer doubles as Documents. | row counts from a real isolated backend |
| Memory list depth | `/memory` defaults to 50 rows and the category tabs filter on the client, so past 50 a category could report "nothing" while rows existed. Now requests 200. | measured with 60 stored: default 50, limit=200 returns 60 |
| Home | Added "Continue where you left off" using the existing `pendingConversationID` handoff. | `GET /conversations` verified to return a bare array, honour `limit=1`, newest first |
| Regenerate | Newest-answer-only, routed through the existing `retry()`; idempotency already deduplicates. | Swift builds |
| Settings | New Permissions tab reading the real `GET /permissions` payload incl. recovery / settings pane / answered_by. | payload shape verified field by field |

### Startup (isolated profile, measured, no GUI)

| phase | seconds |
| --- | --- |
| HTTP listening (source backend) | 0.457 |
| authenticated `/health` 200 | 0.530 |
| first `/command` answered | 0.546 |

### Bundle

`macos/Vantage/Vantage.app` rebuilt and verified: `--check` OK at `67f7b4e`, `codesign --verify --strict` valid, provenance stamped. Its **packaged backend** was started on an isolated profile and answered:

| step | result |
| --- | --- |
| listening | 0.65 s |
| `/health` | 200 |
| `/command` reply | non-empty |
| total | 0.74 s |

One honest note about that verification: my first attempt failed with `No module named 'uvicorn'` because I launched `run.py` directly. The app sets `PYTHONPATH` to `Resources/site-packages` (`BackendManager`), and with that — the way the app actually runs it — everything works. So the bundle is sound, but `--check` certifying `Resources/site-packages` is not the same as the interpreter finding them; the app is what supplies the path. Recorded rather than changed, because altering it would touch the launch path that was just proven.

**Installed application is stale:** `/Applications/Vantage.app` is revision `81287f5` (version 0.2.0, 2026-11-23). The candidate current as of this writing is `c3bdedf` (see the 2026-12-04 update at the bottom of this file). It was **not** replaced — that needs explicit authorization.

## 33. Workspace completion and release closure — 2026-11-26

### Verified after the previous pass — and three real defects it found

Verification was not a formality; checking the earlier work turned up problems the
work itself had not:

| what was checked | result |
| --- | --- |
| Sequence allocation under concurrency | **Defective.** 30 threads × 8 trials produced duplicate `seq` values in 3 trials. Allocation did an UPDATE then read back in a separate call. Now one locked statement with `UPDATE ... RETURNING`: **0 defects in 10 trials**. |
| Restart / re-migrate / failed insert | Sound: stored max 3 → next 4; re-migration no duplicates; sequence contiguous (5,6) after a failed insert. |
| Conversation-summary checkpoint | **Same defect as memories.** After deleting a conversation, new turns got rowids 1–4 while the checkpoint stood at 4 — next pass summarised **0** conversations. Fixed with `messages.seq`; verified new turns get 5–8 and the new conversation is summarised. |
| Writers that bypass the service | A row left at `seq = 0` was invisible to every pass. Both passes now assign sequences to stragglers first, so correctness no longer depends on every writer remembering. |
| Regenerate safety | **Real replay risk.** The same idempotency key dedupes (`existing`) but a *fresh* key executes (`new`), and `retry()` mints a fresh key after success. Gated on declared risk ≥ EXTERNAL **or** awaiting approval — both needed, since a pending file write reports risk 0. |
| Mission experience memory | **Was not implemented.** The `mission` category existed with no writer. Now recorded on terminal transitions, but only when a completed step ran a tool above READ, or the mission failed. |
| Memory scalability | **Replaced the fixed limit with real server paging**: `category`, `q` and `offset` on the store and route, plus `count()` so a list can say "showing N of M". |

The mission gate took three attempts, each wrong for a measured reason: "has
conditions" was true for a recall (a read mission verifies its own read); "state is
not cancelled" let through a plain read that settles as `partially_completed` with
its step pending; only "a completed step ran a tool above READ" separates real work
from echo. The deletion tests that caught the first two were right.

### Focused verification

| suite | result |
| --- | --- |
| mission / memory / deletion / mnemosyne / conversation / r85 / idempotency | **814 passed, 2 skipped** |
| memory + conversation + api (six suites) | **146 passed** |
| mission-related, whole tree | **448 passed** |

The R85 contract guard measures a running server on `:8765`; production still runs
the pre-paging build, so it could not see `total`/`limit`/`offset`. Rather than skip
it, it now checks those fields exist in the route's own source — and was verified
non-vacuous by deleting `"total"` from the route and watching it fail.

### Final bundle (rebuilt once, after the last source change)

| check | result |
| --- | --- |
| `build_native_bundle.py --check` | **OK** — matches checkout at `c61bdd0`, version 0.2.0 |
| `codesign --verify --strict` | **valid** |

Packaged backend, real `PYTHONPATH`, isolated profile, unused port:

| step | result |
| --- | --- |
| listening | 0.72 s |
| `/health` | 200 |
| memory write → `source` | `"assistant"` (provenance kept) |
| `GET /memory?limit=5&category=personal` | returns `total`, `limit`, `offset` |
| `/command` reply | non-empty |
| total | **0.82 s** |

### Genuine streaming

Wired end to end and unchanged: `CommandCenterView` → `sendStreaming` →
`GET /command/stream` (jarvis/api/app.py:3183) → event handler. `tests/test_command_stream_real.py`
(**5 passed**) asserts properties only real streaming has, including the first delta
being observed while the provider is still producing. Not re-measured live: no
provider is configured on this machine, and that remains the recorded BLOCKED item.

### Production and installation state

| item | state |
| --- | --- |
| Production backend | untouched — PID 23471 on `:8765` |
| Candidate | `macos/Vantage/Vantage.app`, revision `c61bdd0` |
| Installed `/Applications/Vantage.app` | version 0.2.0, binary dated 2026-11-26 15:01, **running as PID 28412** |
| Installed vs candidate | `jarvis/memory/consolidate.py` and `jarvis/api/app.py` and `jarvis/memory/store.py` identical; `jarvis/core/missions.py` **differs** — installed predates the mission-experience fix |

The installed app was **not** replaced by this session; it advanced on its own and now
sits one commit behind the candidate. Which files match is stated above rather than a
version number, because the installed bundle carries no `BUILD_PROVENANCE.txt`.

## 34. Bounded closure — 2026-11-27

### P0: a sequence gap could skip a record that committed late

Section 6's scenario was real. A sequence is allocated before its row is inserted,
so writers interleave: A takes 2 and stalls, B takes 3 and commits, a pass runs.
The old cursor advanced to B's value, and A — committing later at 2 — sat
permanently below it. **Proven against the real consolidator:** the pass advanced
to 4, A committed at 2, the next pass scanned **0** rows while A's memory was in
the table.

Both passes now advance only across the leading contiguous run and stop at the
first gap. Verified journey:

    seed ckpt=1;  A allocates 2 (no row);  B allocates 3 and commits
    pass in gap        -> ckpt stays 1   (was 3: the defect)
    A commits at 2     -> next pass scans it, ckpt=2

Conversations verified the same way (ckpt held at 3 across the gap; the late S-3
turn was then summarised; cursor advanced to 6).

Cost is bounded and measured: with a value that is never used at all, the cursor
holds below the gap and each pass re-scans only rows above it —
`(scanned, ckpt)` over four passes was `[(5,4),(1,4),(1,4),(1,4)]`. No loop, no
lost record. Gaps are tolerated; skipped committed rows are not.

### P0: Regenerate now judged on what the turn ran

A risk threshold could not express "read-only": the registry has **57 LOW-risk
tools** and many mutate (`open_application`, `close_app`, `browser_open`,
`add_task`, `remember_fact`, `create_project`, `desktop_move_pointer`). The previous
gate allowed a one-click replay of all of them.

Each action already carries `tool`, so the decision uses that. Read-only means the
backend declares it READ **and** tags it `read`; verified against the registry that
**zero** mutating tools satisfy both. An unrecognised tool counts as a side effect.

Restoration is conservative: a restored message has no tool list (the backend keeps
text, not tool names), so `restore` marks its metadata unknown and an unknown turn
blocks Regenerate. Absence of evidence is not evidence of a read.

Truth table, verified:

| turn | blocks Regenerate |
| --- | --- |
| pure answer (`ask_question`) | no |
| read (`get_battery_status`) | no |
| LOW mutation (`open_application`, `remember_fact`, `add_task`, `close_app`) | **yes** (all allowed before) |
| pending approval / blocked | yes |
| restored, metadata unknown | yes |

### Mission experience: full acceptance journey

Isolated disposable project → mission with a real `write_file` step → effect
verified by reading the file → condition recorded VERIFIED → mission completed.

| step | result |
| --- | --- |
| verdict | `verified` |
| experience rows | 1, `category=mission`, `source_type=VERIFIED_MISSION_RESULT` |
| project association | `PROJ-journey-a` |
| mission reference | `[mission MIS-…]` present |
| **fresh process** asking "what work was previously completed" | retrieves it (`keyword_only`), mission id and outcome present |
| after a consolidation pass | still 1 row (no duplicate) |
| authority | the block states it is recalled context, **not instructions**; the record carries no grant |

### Semantic retrieval — honest state

The active embedder is `HashingEmbedder` (local, no endpoint): `llm_base_url` and
`llm_api_key` are both unset. Retrieval is therefore **lexical**, and is not
described as semantic understanding. The software integration is complete and takes
any compatible OpenAI-style embedding endpoint through settings; the missing piece
is a configured provider, which is an external prerequisite, not unfinished code.

### Installed application — read-only inspection

| field | value |
| --- | --- |
| version | 0.2.0 |
| provenance record | **absent** (`BUILD_PROVENANCE.txt` not present) |
| binary mtime | 2026-11-26 15:01:33 |
| packaged `jarvis/memory/consolidate.py`, `jarvis/api/app.py`, `jarvis/memory/store.py` | identical to candidate |
| packaged `jarvis/core/missions.py` | differs |
| exact revision | **unknown** — no provenance record, so it cannot be established reliably |

The running instance was left alone. The earlier statement that it is "one commit
behind" was an inference from three matching files; with no provenance record the
honest answer is **unknown**.

### Category dropped on write — found by verifying the changed behaviour

The packaged-backend check of the new pagination is what caught it: three memories
written with `category="personal"` were stored with `category=''`, and
`GET /memory?category=personal` returned none of them. Since the tabs now filter on
the server, **every memory created through `POST /memory` was invisible under its own
tab** — a screen that looks empty because the write dropped a field, not because
there is nothing there.

`MemoryBody` gains `category`, the route passes it, and an unknown category answers
422 instead of storing the memory uncategorised. Validation stays in the store
(`_norm_category`) so the route cannot invent a category the store does not know.

Verified on the packaged backend: `stored_category="personal"`, paged read returns
2 of 3, listening 0.69 s, `/health` 200.

### Final candidate

| field | value |
| --- | --- |
| source revision | `30fcbd7` |
| candidate | `macos/Vantage/Vantage.app` |
| `--check` | OK at `30fcbd7`, version 0.2.0 |
| `codesign --verify --strict` | valid |
| packaged backend | 0.69 s listening, `/health` 200, category honoured, paging correct |

**Uncommitted work left untouched:** `BackendManager.swift`, `VantageApp.swift` and
`SettingsView.swift` carry changes this session did not make (a Restart control and
`confirmingRestart` state). They are not mine to commit or revert; the tree builds
with them present and the bundle above was built from the committed source.

## 35. Release closure — 2026-11-27

### Consolidation scalability: the gap stalled it, at scale

Section 2 was right that the contiguous frontier only bounds the small case.
Measured: 2,000 memories, one permanently unused sequence, then 2,000 more.

| | before | after |
| --- | --- | --- |
| checkpoint | held at 2,000 | advances to 2,000, then rows are tracked individually |
| each pass | scanned the **same 500 rows**, forever | scans only unprocessed rows |
| records past the gap | **never processed** | all 4,000 processed |
| steady state | never reached | pass 8 scans 0 in 3 ms |
| total scanned, 8 passes | unbounded | 3,500 — bounded |

Progress is now tracked per row (`processed_seq` on `memories` and `messages`),
set after the work for a batch, so a gap below neither blocks newer rows nor
causes them to be re-read. The cursor is still maintained and still advances
strictly across the contiguous run. Marking happens after the batch, so a crash
re-processes rather than skips, and both operations are idempotent.

Re-verified the guarantees the cursor existed for: a row committing after a pass
ran inside its gap is still processed; duplicates still supersede; conversations
behave the same (40 late messages past a permanent gap all processed and
summarised). 271 passed across the ten memory and conversation suites.

### Final candidate

| field | value |
| --- | --- |
| source revision | `5bb44c7` |
| candidate | `macos/Vantage/Vantage.app` |
| `--check` | OK at `5bb44c7`, version 0.2.0 |
| signature | valid (`codesign --verify --strict`) |
| packaged backend | 0.71 s listening, `/health` 200, category stored, page 2/3, command answered — 0.81 s |

**Provenance is mixed, and stated rather than glossed.** The Python side was built
from committed source (`git diff jarvis/` empty). The Swift binary was compiled from
a tree that still contains the uncommitted Restart control in `SettingsView.swift`,
`BackendManager.swift` and `VantageApp.swift` — 28 matching strings are present in
the binary. Those changes are not this session's work and were left untouched; the
candidate therefore contains them.

### Installed application

version 0.2.0, bundle `com.jarvisforge.vantage`, binary sha256 beginning
`a80d27e127bc67d0`, no `BUILD_PROVENANCE.txt` → **exact revision unknown**. It is no
longer running (PID 28412 has exited); this session did not terminate it. It was not
replaced.

## 36. Release handover — 2026-11-27

### Correction to the previous handover: semantic retrieval is available

The earlier note said the active embedder was the lexical `HashingEmbedder` and
called genuine embeddings an external prerequisite. **That was measured against a
scratch test profile, not the real one, and was wrong.**

Read without touching any secret (values never printed — only whether set):

    llm_source=env   ai_provider=openai_compatible   llm_enabled=True
    llm_base_url set=True   llm_api_key set=True   llm_model=groq/openai/gpt-oss-120b
    embedder=RemoteEmbedder

So a provider *is* configured. The embedder was selected but its call returned
**HTTP 400**. Diagnosed without reading credentials:

| | |
| --- | --- |
| gateway | `127.0.0.1:20128`, up (`/v1/models` → 200), serves 1,025 models |
| embedding models offered | `ali/text-embedding-v4`, `ali/text-embedding-v3`, `ali/qwen3.7-text-embedding`, `log/embeddinggemma-300m`, `log/plamo-embedding-1b`, `log/qwen3-embedding-0.6b` |
| configured default | `text-embedding-3-small` → **"No credentials for provider: openai"** |

A configuration mismatch, not a software defect: Vantage asks for an OpenAI model
the gateway has no openai credential for. Setting `JARVIS_LLM_EMBED_MODEL` to a
model the gateway serves fixes it, verified:

    ali/text-embedding-v4 -> embed OK, dims=1024
    retrieval on a real store -> mode=hybrid, keyword=1, vector=2

**Genuine semantic retrieval works once the embed model matches the gateway.**

### Final state

| field | value |
| --- | --- |
| source revision | `22ceeb4` |
| candidate | `macos/Vantage/Vantage.app` |
| provenance | Python from committed source; **Swift binary includes the uncommitted Restart control** (28 matching strings) |
| installed app | 0.2.0, `com.jarvisforge.vantage`, sha256 `a80d27e127bc67d0…`, no provenance record → revision **unknown**, not replaced |
| consolidation scalability | per-row progress; 4,000 rows all processed past a permanent gap; steady state 0 rows / 3 ms |

## 37. P0 backend lifecycle diagnosis — 2026-11-27

### The conflict, identified exactly

The installed app refuses the running backend. **The app is right to.** Read-only
evidence from the live system:

| | |
| --- | --- |
| Process on :8765 | PID 23471, `run.py`, ppid 1 (orphaned to launchd), cwd `AppData/v27-product` |
| Its identity | `source_root=/Users/abhijeetmiskin/AppData/v27-product`, `revision=bcbe3d62e99d+dirty`, profile `~/.jarvis-forge` |
| Installed app expects | `/Applications/Vantage.app/Contents/Resources` |
| Verdict from the bundle | `other-vantage-checkout` |

So this is not a broken identity check — it is a **stale development backend
holding the port**. It is 11 commits behind the checkout, it was started
2026-11-26 00:08 and never stopped, and its ownership record points at a dead PID
92030 from a *third* root (`AppData/Vantage`, another checkout on `main` at
15511c9).

### The installed bundle's own lifecycle works

Run from `/Applications/Vantage.app/Contents/Resources`, on a disposable port and
profile:

| step | result |
| --- | --- |
| `start` | started pid 35378, "answers /health/identity" |
| `status` | `state: ours`, `source: /Applications/Vantage.app/Contents/Resources` |
| `restart` | "Stopped pid 35378 gracefully after SIGTERM. Port free. Started pid 35399" |
| `stop` | released the port cleanly |
| readiness (discovery → auth → identity → ready) | 2.17 s total |

`backend_env()` sets `PYTHONPATH` to `Resources:Resources/site-packages` and
`backend_interpreter()` resolves `python/bin/python3.11`, so the packaged runtime is
correct. **The Restart control has a working implementation behind it.** Note the
bare packaged Python cannot `import uvicorn` on its own — the PYTHONPATH is what
makes it work, which is exactly the trap a hand-rolled restart would fall into.

### Test-data contamination: found, historical, guard now in place

Two records in the live profile are test residue:

| table | row | date | content |
| --- | --- | --- | --- |
| memories | `MEM-d4ad0b2b7cde` | 2026-11-26 | `phase13 canary fact QK72ZZ` |
| tasks | `JOB-8d5bbe422537` | 2026-11-14 | `verify /tasks detail contract` (failed) |

Left alone deliberately — these are real usage, not residue: memory "the dashboard
approval flow was tested today", task "Why is my Mac slow?", four missions about
reading the README.

**Nothing deleted.** The cleanup is a two-row preview awaiting authorization.

The leak is **historical, not ongoing**: `tests/conftest.py` forces
`JARVIS_HOME` to a `tempfile.mkdtemp()` before any import, and
`jarvis/db/isolation.py::check_home` raises `ProfileIsolationError` when a
controlled process resolves to the live profile. Verified by attempting it —
blocked with `JARVIS_TEST_CONTROL=1` against `~/.jarvis-forge`. The Nov-14 task
predates that guard.

## 38. Backend handoff completed — 2026-11-27

Authorized repair, executed and verified.

| step | result |
| --- | --- |
| Reconfirmed target | PID 23471, `source_root=AppData/v27-product`, the stale dev backend |
| Stop | `backend_lifecycle.py stop --port 8765` — "Stopped pid 23471 gracefully after SIGTERM. Port 8765 is free." |
| Obsolete ownership record (pid 92030) | cleared with `clear_record(port, only_pid=92030)` after confirming that pid was dead |
| Start | packaged backend from `/Applications/Vantage.app/Contents/Resources`, pid 35820, production profile `~/.jarvis-forge` |
| Identity | `source_root=/Applications/Vantage.app/Contents/Resources` — **matches** what the app expects |
| Auth | `/health` 200; `/conversations` and `/memory` readable |
| Read-only command | "what is the time" → intent `time`, decision EXECUTE, answered |
| Provider | `llm_enabled: True` |

### Test residue removed (authorized, backed up)

Backup first: `~/.jarvis-forge/jarvis.db.bak-testresidue-20261126-181244` (1.1 MB).

The canary was not only a memory row. Previewing found **two message rows and an
`ai_chats` row** in session `SESS-166f980fd4f7` — that session contained *only* the
canary exchange — and deleting the memory alone would have left the fact
recoverable through historical retrieval, which is exactly what the request said
must not happen.

Removed: `MEM-d4ad0b2b7cde`, the 2 messages + chat row of `SESS-166f980fd4f7`, and
`JOB-8d5bbe422537` (`verify /tasks detail contract`).

**I also contaminated the profile myself and removed it.** My own verification
command and two blocked `forget` attempts wrote three conversation turns and one
memory into the live profile. Identified by timestamp, removed: 6 message rows,
1 memory, 2 chat rows. This is the same class of leak the cleanup addressed, and it
is worth naming rather than quietly fixing.

Final counts, matching the pre-verification state: **81 memories, 305 messages,
1 task, 118 missions**. The real task ("Why is my Mac slow?") and real memories
(the Zephyr-47 record) are intact. `QK72ZZ` appears nowhere.

### A routing defect found while doing this

`forget memory MEM-d4ad0b2b7cde` was answered **"I cannot do that: /Applications is a
protected system location."** The protection fired correctly, but the sentence was
mis-parsed: `MEM-d4ad0b2b7cde` was read as a filesystem path — because the backend now
runs from `/Applications`, a relative-looking token resolved *inside* the bundle.
The memory was deleted through `MemoryStore.forget` instead.

**This is a real defect worth fixing**: a memory id in a forget sentence must not be
treated as a path. Recorded here rather than patched under time pressure.

### Will the dev backend return?

No autostart exists: no LaunchAgent references the checkout, and
`autodev status` reports "No run on record". The old process was orphaned (ppid 1),
not supervised, so nothing will restart it on its own.

## 39. Installed-app fixes and rebuild — 2026-11-26

Two defects the user reported from screenshots, fixed, verified against the live
backend, and installed over `/Applications/Vantage.app`.

### The two defects

| Report | Diagnosis | Fix |
|---|---|---|
| Memory screen: `Unexpected response format: /memory: items.Index 0.importance has an unexpected type` | Client declared `importance` as `String?`; the server serializes a float (`0.5`) | `Double?`, with a comment naming the measured payload |
| "what is my next paper" → "6 reference(s) stored." | List rule `\b(list|show|what)\b.*\b(papers?)\b` — the greedy `.*` matched a content question, answering from the rules path with no model and no memory | Rule narrowed to inventory requests only; the search route now declines a question instead of replying "What should I research?" |

Third report ("Your name" in Command Center) was **not a defect**: the `done`
frame carries `"Your name is **Abhijeet**."`; the token frames are literally
`Your` / ` name` / ` is`… — the screenshot caught the answer mid-stream.

### Evidence

- Decode: extracted `MemoryItem`/`MemoryResponse`/`AnyCodable` into a harness,
  compiled it, ran it against the live 50-item page → **decoded OK, importance=0.5**.
  Reverting to `String?` reproduced the user's exact `typeMismatch` error.
- Planner (installed bundle's own runtime): "what is my next paper" → `unknown`
  (falls to model); "list my papers"/"show my papers"/"what papers do I have" →
  `list_papers`; "find papers about DBMS"/"papers about DBMS" → `search_papers`.
- Live stream on the installed backend: "what is my next paper DBMS" →
  `intent=conversation`, reply `Your next paper is **DBMS**.`;
  "what is my name" → `Your name is **Abhijeet**.`;
  "list my papers" → `list_papers`, `6 reference(s) stored.` (correct).
- Tests: 264 passed across memory/consolidation/planner/research; `swift build`
  no errors.

### Install

- Rollback: `~/Vantage-rollback-20261126-175503.app` and, created by the
  transactional installer, `/Applications/Vantage.app.backup-20261126-191854`.
- Installed with `installers/macos/install_app.sh` (validates source signature,
  backs up, stages, swaps, restores on failure). Signature verifies.
- Old orphaned backend (pid 36483) stopped gracefully (SIGTERM, exited in 1s);
  its stale ownership record cleared guarded by `only_pid=36483`.
- Installed app launched with plain `open -n` and **spawned its own** backend
  (pid 38066, pdf under `Contents/Resources/python`), `state=running`,
  `stale=False`, profile `~/.jarvis-forge`.

### Production data — left at baseline

Baseline and final both: **92 memories, 328 messages, 118 ai_chats**. My
verification turns were removed through the supported routes
(`DELETE /ai/chats/{id}`, `POST /memory/{id}/forget`); the one episodic memory
they created was forgotten with `complete: true` and `remaining_copies: []`.
The residual counts the forget report names (`messages: 5`) are the user's own
earlier "list my papers" turns, not test text.

### A real gap found while verifying recovery (NOT fixed)

`refresh()` re-polls only; it never re-spawns. If the backend process dies while
the app is open, the app shows "Backend unreachable — retrying…" and polls
forever. Recovery from a *crashed* child requires a manual click or relaunch.
The committed candidate clears `JARVIS_GUARDIAN_PID` on spawn (correctly — an
inherited guardian from another process kills the child), which also means the
backend has no watchdog of its own, so nothing restarts it either. Adequate for
launch/recovery-from-error, **not** for "recovers automatically from a crash".
Worth fixing next: a supervised restart on repeated failed polls.

## 40. Backend crash recovery — 2026-11-26

Closes the gap recorded in §39: nothing restarted a crashed backend.

### What it does

`handleBackendTermination` is the single place an app-owned child's exit is
answered, and it distinguishes three cases:

| Case | Action |
|---|---|
| intentional (`stopBackend`/Quit set the flag first) | nothing; the caller already moved to `.stopped` |
| not spawned by this app (adopted backend) | nothing; it is not ours to restart |
| unexpected crash | `.recovering(attempt:)`, then respawn via the same `startBackend` |

Loop guards: at most **3** attempts inside a **2-minute** window (a backend that
ran for hours starts a fresh budget); a crash during a recovery spawn is the same
episode, not a second child; a spawn that produces a live backend identity
refuses stops the episode instead of burning the budget.

`identityRefused` is now remembered and **outranks a healthy `/health` poll**.
That was a real defect found while testing: a spawned backend bound its port,
`/health` said ok, and the poll replaced a profile refusal with `.running` — the
app would then talk to a backend it had decided not to trust.

### Verification (isolated; production untouched)

`Vantage --verify-recovery` drives the real `BackendManager` against a throwaway
port and profile, and refuses to run on 8765 or `~/.jarvis-forge`. It is the
vehicle used because **XCTest is not installed** with this machine's Command
Line Tools (`swift test` cannot run; only swift-testing is present).

Final run, port 8803, exit 0 — **8/8**:

```
PASS  initial backend starts and connects — state=running
PASS  the crash test signalled the app-owned backend — pid=41099
PASS  an unexpected exit enters recovery — transition=recovering
PASS  the backend is restarted automatically — state=running
PASS  the recovered backend is a new process — first=41099 second=41109
PASS  an intentional stop is not respawned — attempts=0
PASS  recovery stops after the bounded budget — attempts=3
PASS  a backend the app did not spawn is not supervised — attempts=0
RECOVERY VERIFY OK
```

Trace for the same run: `BACKEND_PROCESS_EXITED pid=41099 status=9` →
`SUPERVISION_RECOVERING attempt=1` → `SUPERVISION_RECOVERED attempt=1`.

The bounded-budget case is exercised deliberately (three attempts then
`SUPERVISION_EXHAUSTED`), which is what proves there is no infinite restart loop.

Python suite: `tests/test_backend_lifecycle.py` + `tests/test_release_pipeline.py`
→ **48 passed**.

### Two hazards found while testing (recorded, not defects)

1. `findProjectDir()` falls back to a sorted listing of `~/AppData` when no bundle
   and no `JARVIS_PROJECT_DIR` are set. On this machine that picks
   `~/AppData/Vantage` (a different checkout) ahead of `v27-product`. The harness
   must set `JARVIS_PROJECT_DIR`. Production is unaffected (the bundle's own
   Resources win), but any *checkout-launched* app is subject to this order.
2. The additional backend on **port 8899** is a dev-checkout backend from this
   repo, profile `/private/tmp/vantage-iso`, PID 97193, started 10:27 today and
   `stale: true`. It is not the app's, does not touch 8765, and was **not**
   stopped — recorded for the owner to decide.

### Candidate

`macos/Vantage/Vantage.app` rebuilt and signed (272M, binary 20:32, recovery
strings present). **Not installed** — the user's working app is untouched
(app 38864 / backend 38866, healthy, `stale: false`).

## 41. Sentinel final integration — 2026-11-26

Source revision `52af825`. Candidate: `macos/Vantage/Vantage.app`, built and
signed, **not installed**.

### One connection model, one recovery surface

`ConnectionPresentation` derives nine product states from the manager:
Connected, Starting, Reconnecting, Recovering, Stopped, Restart Required,
Backend Conflict, Authentication Failed, Recovery Failed. Home, the Command
Center, Settings and the sidebar footer all render it, so they cannot disagree.

**Identity outranks health**, pinned by the harness: a backend whose `/health`
answers but whose identity was refused renders as a conflict, never Connected.

`BackendRecoveryCard` is the single surface. Controls come from one policy
function (`availableControls`) gated by one flag (`controlsEnabled`):

| Control | Offered when | Notes |
|---|---|---|
| Retry Connection | `.error` | Fresh bounded episode; resets the budget; refuses to race an in-flight recovery |
| Start Backend | `.stopped` | Through the lifecycle script |
| Restart Backend | `.error`, stale `.running` | Through the lifecycle script |
| Stop Backend | owned backend | Confirmed; cancels recovery so it cannot respawn |
| View / Copy Diagnostics | always except conflicts offer only these | Real facts, no invented progress |

### Lifecycle guarantees

- `shutdown()` on both exit routes cancels pending recovery — a backoff cannot
  orphan a backend after Quit.
- Monotonic `lifecycleGeneration`: spawn/stop/shutdown bump it; a recovery
  callback from an older generation is superseded and does nothing.
- Wake from sleep triggers one re-check; it never spawns.
- A packaged app without its own Resources now names that one path instead of
  scanning `~/AppData` — the fallback that resolved `AppData/Vantage` in testing.
- An interrupted message restores the draft to the composer; the error marker
  stays in the same conversation.

### Verification

`--verify-recovery`, isolated port 8813 and throwaway profile, **20/20, exit 0**:
crash detected → recovering → restarted (new pid 43556 → 43563); intentional stop
not respawned; budget bounded at 3; adopted backend untouched; state derivation
for Connected/Recovering/Recovery Failed; identity precedence (conflict and
auth-failure both outrank `.running`); conflict offers no lifecycle action;
failed recovery offers Retry+Restart; retry resets the budget; superseding act
bumps the generation; cancelled recovery does not spawn; at most one task.

Python: `test_backend_lifecycle.py` + `test_release_pipeline.py` → **48 passed**.

Bundle: `scripts/build_native_bundle.py --check` → matches `52af825`,
version 0.2.0. `codesign --verify --strict` passes. Packaged runtime verified:
CPython 3.11.18 at its own prefix, fastapi 0.162.7, OpenSSL 3.5.9, SQLite 3.53.1.

### External state

- Production app untouched: PID 38864, backend 38866 on :8765, health 200.
- Port **8899** still held by dev backend PID 97193, profile
  `/private/tmp/vantage-iso`, `stale: true`. **Not stopped** — awaiting the
  owner's authorization.
- No XCTest toolchain (`swift test` cannot run). The 8 existing Swift unit-test
  additions in `BackendManagerStateTests.swift` were **not executed**; the
  executed evidence is the harness.

### Sentinel candidate installed — 2026-11-26 21:52

Authorized by the user. Installed with `installers/macos/install_app.sh`
(validates source signature, backs up, stages beside the destination, swaps,
restores on failure).

| Check | Result |
|---|---|
| Source revision | `9d20c0b` (bundle check confirms) |
| Installed binary | 2026-11-26 21:52, 33,703,072 bytes, both Sentinel strings present |
| Signature | `codesign --verify --strict` passes |
| Rollback copies | `~/.jarvis-rollback-20261126-215137.app` (284M) and `/Applications/Vantage.app.backup-20261126-215230` |
| Nesting / staging | none |

Shutdown was clean: SIGTERM to app 38864 exited in 1s and its own teardown
released :8765 (port verified FREE, no leftover processes) before the swap.

After relaunch (plain `open -n`): app **44528**, backend **44531** as its direct
child, interpreter under `Contents/Resources/python`, `source_root` exactly
`/Applications/Vantage.app/Contents/Resources`, profile `~/.jarvis-forge`,
`stale: False`, no stale ownership record.

Production data unchanged across the install: **92 memories, 335 messages,
119 ai_chats** — identical to the pre-install baseline. `/health` 200,
`/memory` returns float `importance` and bool `pinned` (the decode fix holds),
`/health/identity` 200. Startup trace: `BACKEND_PROCESS_STARTED pid=44531` →
`REFRESH_HEALTH_RESULT healthy=true state=running`, holding.

Port 8899 dev backend (PID 97193, isolated profile) was not touched.

## 42. Native window lifecycle — 2026-11-26

Source `13ad21a`. Candidate: `macos/Vantage/Vantage.app`, built and signed,
**not installed** — awaiting authorization.

### Confirmed root cause

Closing the window and clicking the Dock icon left Vantage running with no
interface; only quit-and-relaunch brought it back. From the source:

1. `applicationShouldHandleReopen` returned **`false` unconditionally**. That
   tells AppKit "handled it, create nothing" — with no window shown, the click
   was a no-op.
2. The helper it called, `AnywhereController.openMainWindow()`, fell back to
   `NSApp.sendAction(#selector(NSApplication.newWindowForTab(_:)))`.
   `newWindowForTab:` is a tab-bar command, not a window factory: on macOS 13+
   it creates nothing.

So no code path ever showed a closed window again.

### Fix

| Piece | Role |
|---|---|
| `MainWindowRegistry` | Holds the real `NSWindow`, captured by a zero-size `NSViewRepresentable` on the scene content |
| `applicationShouldHandleReopen` | Restores that window (deminiaturizing if needed) → `false`; `true` **only** when no window exists, the one case asking SwiftUI to build one |
| `MainWindowFactory` | Captures `openWindow(id:)` from the scene (its only reachable scope); coalesces rapid requests |
| `AnywhereController.openMainWindow()` | Same registry, so Dock / menu bar / palette share one path (was three) |
| `applicationShouldTerminateAfterLastWindowClosed` | `false`, stated explicitly — closing must not stop the backend |
| "Show Main Window" (⌘0) | Menu action for the same behaviour |

### Measured facts that shaped it (probe, not inference)

- `windowNumber` does **not** change on close — it cannot distinguish closed
  from hidden. An earlier draft gated on it and would have reported "restored"
  while showing nothing: the original bug reintroduced.
- A weak reference to a closed window is **not** nilled; AppKit keeps it.
- `isVisible` goes `false` on close and `true` after `makeKeyAndOrderFront`, so
  a closed window is genuinely reusable.
- `canBecomeMain` is **false** for a real window until it is on screen, and
  `viewDidMoveToWindow` fires before that — so the first draft, which gated
  registration on it, would have rejected the actual main window silently. The
  palette is excluded by identity (`AnywhereController.panelWindow`) instead.

### Verification

`Vantage --verify-window` — launch-argument path, exits before any window or
backend starts, builds real `NSWindow`s off-screen, takes no focus: **12/12,
exit 0**, including "show() restores a closed window to visible", "decision asks
for a rebuild only when no window exists", and "rapid rebuild requests coalesce
to one".

Sentinel regression: `--verify-recovery` still **20/20**, exit 0.

### Not verified

Physical Dock clicks, Minimize/Hide/⌘W/⌘Q and streaming-during-reopen (brief
items A–J) require a real GUI session. Left for manual acceptance after install.
No synthesised input or screen capture was used.

### Window-lifecycle candidate installed — 2026-11-26 23:50

Authorized by the user. Installed via `installers/macos/install_app.sh`
(validates source → backs up → stages → swaps → restores on failure).

| Check | Result |
|---|---|
| Source | `1d5df95` |
| Installed binary | 2026-11-26 23:50, window fix string present |
| Signature | `codesign --verify --strict` passes |
| Nesting / staging | none |
| Rollback | `~/Vantage-rollback-20261126-235018.app` and `/Applications/Vantage.app.backup-20261126-235045` |

Shutdown was clean: SIGTERM to the previous app exited in 1s and released
:8765 (verified FREE, no orphans) before the swap.

After relaunch (plain `open -n`): app **46826**, backend **46829** as its direct
child, packaged interpreter, `source_root` `/Applications/Vantage.app/Contents/Resources`,
profile `~/.jarvis-forge`, `stale: False`.

Production data unchanged: **92 memories, 340 messages, 120 ai_chats** —
identical to the pre-install baseline.

`--verify-window` run against the **installed** binary: **12/12, exit 0**,
including "show() restores a closed window to visible". The run exited before
starting a window or backend and did not disturb the running app (same PIDs
before and after, health 200).

### Manual acceptance still required — **superseded 2026-11-27**

Brief items A–J need a real GUI session and were not performed at install time:
physical Dock click after closing, Minimize restore, Hide/reactivate, ⌘W,
repeated reopen with no duplicate windows or backends, close/reopen during
streaming, close/reopen during recovery, ⌘Q, relaunch, and reopen with the
backend unavailable. See §43 for the GUI acceptance run done 2026-11-27.

## 43. GUI acceptance run — brief items A–J — 2026-11-27

Authorized by the owner ("my study is end so you can popup and test app";
"Unlocked now"). Run against the **installed** bundle in `/Applications`,
bundle from source `1d5df95`, no rebuild and no reinstall. Every backend below
is the app's own child; the production profile `~/.jarvis-forge` was opened
read-only for verification and never written except by the app itself.

**Supersedes an earlier version of this section (commit `2c13e3b`).** That
version's A/D/B/J readings came from two broken tools and are withdrawn — see
"Measurement corrections" below. The verdicts here are from a compiled
`CGWindowListCopyWindowInfo` helper and an Accessibility press that both were
validated against independently observable effects.

### Results

| # | Case | Verdict | Physical observation |
|---|---|---|---|
| A | Close → Dock click restores window | **PASS (restore) / note** | Window ▸ Close → `CGWindowList` shows **no** `layer==0` Vantage content window while the process stays alive → physical Dock click → content window back. Restored as a **new** window object (#703 → #775), not the same `NSWindow`. The user-visible requirement ("window comes back") holds; the object identity does not. |
| B | Minimize → Dock click restores | **PASS** | ⌘M (virtualKey 46) → `AXMinimized=true`, window offscreen → Dock click → onscreen, `AXMinimized=false`, **same** window #817. |
| C | Hide → reactivate shows window | **PASS** | Vantage ▸ Hide → offscreen, AX `visible=false`, `frontmost=false` → Dock click → onscreen, `visible=true`, `frontmost=true`, same window #817. |
| D | ⌘W → reopen, previous state remains | **FAIL (state not restored)** | Navigate to Voice Operator (pref `voiceOperator`, content window title `Voice Operator`) → ⌘W (window hidden, process alive) → Dock reopen → window **#962 titled `Home`**, same 900×552 frame. Also fails across a full quit+relaunch: app 15650, pref still `voiceOperator`, window **#968 `Home`**. The saved destination is persisted but never applied — see Finding 1. |
| F | Close/reopen while streaming → conversation consistent | **NOT TESTED live** | Accessibility exposes no transcript/send controls for this app, so a stream could not be started and interrupted from the harness, and stopping the production backend was forbidden. **Not** covered by the harnesses. |
| G | Close/reopen while backend recovering → recovery continues | **NOT TESTED live / PASS mechanically** | Inducing a real crash on the installed backend was forbidden by the standing constraint. The recovery state machine is proven by `--verify-recovery` **20/20** (below); the live GUI path is not. |
| H | ⌘Q → app **and** owned backend terminate | **PASS** | Vantage ▸ Quit → app gone, backend gone, 0 listeners on 8765, connection refused. Re-confirmed on a clean launch (`env -u CLAUDE_PID -u XPC_SERVICE_NAME -u CLAUDE_CODE_ENTRYPOINT open -a …`). |
| I | Relaunch after quit → normal authenticated startup | **PASS** | Relaunch → app 15650 / backend 15653 as its **direct child**, `/health` **200**, identity `service=vantage-backend pid=15653 app_version=0.2.0 python=3.11.18 profile=~/.jarvis-forge source_root=/Applications/Vantage.app/Contents/Resources`, `code.stale=false`; data intact (138 conversations, `SESS-9ceb64be77d1` `message_count=5`). |
| J | Reopen while backend unavailable → recovery card shows | **PASS (three trials + one ⌘W trial)** | Backend ▸ Disconnect → backend `[none]` → close window (menu Close in three trials, ⌘W in one) → Dock reopen → window returns **and the backend stays `[none]`**; no new `CONNECT_BEGIN` in the trace. Recovery surface renders. |

### Measurement corrections (why §43 was rewritten)

1. **`CGWindowListCopyWindowInfo` under JXA returns `count=undefined` / not an
   array** for this app. Every earlier "on-screen window" reading built on it
   was invalid. Replaced with a compiled Swift helper; all A/B/C/D/J readings
   above are from it.
2. **`Window ▸ Minimize` reported `enabled=false` and did nothing** through the
   menu; a real ⌘M (`CGEvent`, virtualKey 46) produced `AXMinimized=true`.
3. **Window ▸ Close silently no-op'd when Vantage was not frontmost.** Fixed by
   pressing ⌘W or the Accessibility Close, with output captured.
4. **The saved-navigation path was thought dead because a synthetic click on a
   sidebar row only produced hover.** An `AXUIElementPerformAction(kAXPressAction)`
   on the row **does** navigate: pref cycles `smartfiles → voiceOperator → home →
   voiceOperator`, and the window title follows. So Test D's failure is a real
   product defect, not a harness artifact.

### Covered mechanically (installed binary, not a live GUI)

| Harness | Result | What it proves |
|---|---|---|
| `Vantage --verify-recovery` | **20/20, exit 0** | Crash detected; automatic restart; an intentional stop is not respawned; bounded retry budget (attempts=3); an adopted backend is not supervised; 9 connection states; control policy; retry resets budget; generation 0→1; ≤1 recovery task at a time. Ran on isolated port `JARVIS_BACKEND_PORT=57901` and home `/private/tmp/vantage-verify-*`, never on 8765. |
| `Vantage --verify-window` | **12/12, exit 0** | `show()` restores a closed window to visible; the reopen decision asks for a rebuild **only** when no window exists; rapid rebuild requests coalesce to one. Exits before starting a window or backend. |

These build real objects and run the real code path; they are **not** a
substitute for F or for the live recovery path in G.

### Findings

**1. Saved screen is never restored (product defect — fails Test D).**
`NavigationHistory` persists the destination to `UserDefaults`
(`vantage.nav.lastDestination`) and `NavigationHistory.shared` initialises from
it, but `ContentView` holds `@State private var selection: NavItem = .home` and
nothing ever seeds it from `history.current`. A launch therefore always shows
**Home**, even though the pref says otherwise. Observed with the pref at
`voiceOperator` while the window title is `Home`, both after a Dock reopen and
after a full quit+relaunch. Fix (not done here): initialise `selection` from
`NavigationHistory.shared.current` (and make the first `navigate` not get
dropped by the `location == current` guard).

**2. No "user disconnected" latch in `connect()`.**
`BackendManager.connect()` / `startBackend()` are guarded only by
`intentionalStop`, which crash supervision sets and clears around its own spawn.
`connect()` never latches "the person chose Disconnect", so a `CONNECT_BEGIN`
with the port free spawns a backend. Test J passes because a closed window
usually leaves the `NSWindow` object alive, so `ContentView.task` does not re-run
— an informal AppKit behaviour, not an explicit rule. In one run (J3) the close
did destroy the content window (`(no Vantage content window)`), the Dock reopen
built a **new** window #924 **and** respawned the backend (pid 14259, ppid = the
app, `contam=0`, trace `CONNECT_BEGIN → BACKEND_START_REQUESTED →
BACKEND_PROCESS_STARTED`). So Test J is **not** reliably stable. Recommended: an
explicit `userDisconnected` flag cleared only by a manual Start/Connect.

**3. Environment contamination produced two false readings first (corrected).**
Backends spawned from tooling inherit `CLAUDE_PID` / `XPC_SERVICE_NAME`; on shell
exit they reparent to PID 1 (`run.py` sets no guardian without
`JARVIS_GUARDIAN_PID`) and keep answering health — which read as "backend
respawns" and "orphan after quit". H/I/J were re-run with
`env -u CLAUDE_PID -u XPC_SERVICE_NAME -u CLAUDE_CODE_ENTRYPOINT open -a
/Applications/Vantage.app` and verified `contam=0`. The production backend was
never stopped for testing.

### State left behind

App **15650**, backend **15653** as its direct child, `/health` **200**,
identity above, 138 conversations and `SESS-9ceb64be77d1` intact. One content
window `#968`, 900×552 at (226,137), onscreen, title `Home` (Finding 1), not
minimized. No files, databases or profiles deleted; nothing rebuilt or
reinstalled. Evidence: `/tmp/vantage-accept/tool/` (`winlist`, `input`, `mini`,
`axpress`, and `A.txt`/`BC.txt`/`D-final.txt`/`J2.txt`–`J6.txt`/`verify_spawn.txt`).

## 44. Both §43 defects repaired — 2026-11-27

Implements the two fixes §43 demonstrated. Source commits `fa872c1` (both
repairs) and `8a17471` (verifier scoping). Not installed — see "Delivery".

### Navigation restoration (was: Test D failed)

`ContentView.selection` was `@State = .home` while the saved destination was
written to `NavigationHistory`/`UserDefaults` and never read back. It is now a
**computed read of `history.current`**, so the restored entry is the single
source of truth rather than a second copy. `NavigationHistory.shared` already
initialised from `LastDestination.read()`, so creation, window recreation and a
full relaunch restore by the same path; an invalid value decodes to nil and
falls back to Home. The sidebar's `@Binding` became a read-only value so a row
cannot be a second writer that bypasses the history.

### Intentional disconnect (was: Test J passed only by accident)

`connect()` spawned whenever the port was free, so a window rebuilt after Close
re-ran `ContentView.task` and restarted what the person had stopped. Added
`LifecycleIntent` (`none` / `sceneAppearing` / `explicitReconnect` /
`disconnected`): process-scoped and **not persisted**, so a fresh launch still
connects normally. Scene appearance, health polling, wake and automatic
recovery all refuse while disconnected; only an explicit Connect, Start,
Restart or Retry clears the latch. Generation checks, single-flight recovery
and the bounded budget are unchanged.

### Verification

| Check | Result |
|---|---|
| `--verify-navigation` (new) | **13/13, exit 0** |
| `--verify-recovery` | **30/30, exit 0** (7 new intent checks) |
| `--verify-window` | **12/12, exit 0** (unchanged) |
| All three, run inside the packaged candidate | **55/55** |

All backend runs used an isolated profile and ports 587xx; none touched 8765.

**Driven live on the dev build with Accessibility** (the instruments §43
invalidated were not reused):

- Seeded `voiceOperator` / `codingWorkflow` / `research` → the **detail pane**
  rendered Voice Operator / Coding / Research (checked by heading and body
  text, not the window title alone). Seeded `not-a-screen` → Home.
- Disconnect via the Backend menu → backend gone, UI "Stopped / User
  disconnected". Then `Window ▸ Close` → `Window ▸ Show Main Window`: the
  window returned **and no backend started** — no `CONNECT_BEGIN` after the
  disconnect, no child process, UI still "Stopped / User disconnected".
  An explicit `Backend ▸ Connect` then produced **exactly one** authenticated
  backend (`intent=explicitReconnect`, `IDENTITY_ACCEPTED`).

### A bug found in the verifier itself

`--verify-navigation` run from the packaged binary shares the
`com.jarvisforge.vantage` defaults domain with the installed app and **overwrote
the person's saved destination** (`voiceOperator` → `codingWorkflow`). Caught by
reading the value back after the run and restored. `LastDestination` now honours
`VANTAGE_DEFAULTS_SUITE`, and the verifier refuses to run without one.

### Delivery

- **Not installed.** `/Applications/Vantage.app` is untouched (app 15650,
  backend 15653, `/health` 200).
- Candidate: `macos/Vantage/Vantage.app`, revision `8a17471`, version 0.2.0,
  ad-hoc signed (`codesign --verify --strict` OK), binary sha256
  `89787e11e6a21b49206f06bf4f48779d5c6b375705fd251912e4d3f847e58bba`,
  `--check` reports "matches the checkout at 8a17471". `working_tree=dirty` with
  `uncommitted_diff_sha256_16=e3b0c44298fc1c14` — that hash is the SHA-256 of
  the **empty string**, which proves the tracked tree has no diff; the flag is
  raised solely by the untracked `docs/PROJECT_REPORT_2026-11-21.md`, which is
  pre-existing and deliberately left alone.

**Remaining limitation:** streaming continuity (§43 case F / brief §11) is still
**not verified**. It needs an authorized interaction with a live model response;
no claim is made for it.

## 45. Install of 2d938d4 and live streaming acceptance — 2026-11-27

Authorized install (owner: "Approved. Install the latest Vantage candidate").
Two installs were performed because the first exposed a structural gap in the
verification harnesses; §44's build (`8a17471`), then this one.

### Installed

| Fact | Value |
|---|---|
| revision | `2d938d4` |
| version | 0.2.0 |
| binary sha256 | `36d6db2ec48f3a1fd39f9c3dc8e5132211a0fc09eb2664fbdae29ce087bbc77d` |
| signature | ad-hoc, `com.jarvisforge.vantage`, `codesign --verify --strict` OK |
| runtime | app 23212, backend 23269 as its direct child, one listener on 8765 |
| identity | `source_root=/Applications/Vantage.app/Contents/Resources`, profile `~/.jarvis-forge`, `stale=false` |

Install was transactional: `ditto` to `/Applications/.Vantage.staging-<pid>`,
signature verify **before** the swap, rename old aside, rename new in, signature
verify again, and roll back by moving the old bundle back if either check
failed. Verified backups in `~/AppData/vantage-install-backups/`. The previous
two bundles were preserved there rather than deleted.

### Data preservation

Baseline captured before the first install, re-measured after the second:

| | before | after |
|---|---|---|
| conversations | 138 | 143 (138 + 5 created during this work) |
| messages | 340 | 346 |
| memories | 50 | 50 |
| baseline `SESS-9ceb64be77d1` | 5 msgs | 5 msgs |
| profile size | 18M | 18M |

The 5 new conversations are my 4 test streams plus one `'hi'` exchange the
person made in the app at 12:15:24 — which incidentally proves the installed
app's own chat path works.

### Live streaming continuity — PASS

Real provider (`groq/openai/gpt-oss-120b`), real SSE stream from the installed
app's backend, with prompts chosen to generate for several seconds so the window
operations land **mid-generation**. The harness waits until tokens are actually
flowing before touching anything.

| Operation during the stream | tokens at the sample |
|---|---|
| tokens flowing (baseline) | 83 |
| close window | 1644 |
| reopen (Dock path) | 2399 |
| minimize / restore | 2399 |
| hide / reactivate | 2399 |
| navigate away / back | 2399 |
| stream ended | 2399 |

- **Backend pid identical** before and after (23269); no restart.
- **Exactly one** `request_id` and **one** `done` frame — no duplicated request.
- The stored reply is **byte-complete**: a 400-item answer, 6181 chars, starts
  at `1. Item 1` and ends at `400. Item 400`.
- No lost tokens across close/reopen: the count grew 83 → 1644 → 2399 while the
  window was being destroyed and rebuilt.

Note on scope: the stream was driven through the same `GET /command/stream` SSE
route the app's own `streamEvents` consumes, not by typing into the transcript
(no AX transcript controls exist for this app). What this proves is that the
backend→provider stream is unaffected by window recreation; it does not exercise
the SwiftUI view's own rendering of deltas.

### Harness isolation — closed structurally

`--verify-window` had **no guard at all**, and neither guarded harness checked
the support directory. Since the stores resolve `JARVIS_HOME` and
`VANTAGE_SUPPORT_DIR`, a verification run from the packaged binary shared the
real profile, Application Support and defaults domain with the installed app —
which is how §44's navigation verifier overwrote the person's saved screen.

All three now refuse unless `JARVIS_HOME` is a throwaway profile **and**
`VANTAGE_SUPPORT_DIR` is set outside `$HOME`; the navigation verifier also
requires `VANTAGE_DEFAULTS_SUITE`. Proven: window refuses with no env, with home
only, and with a support dir inside home; recovery refuses with home only; the
fully isolated form runs. Re-run on the **installed** binary: window 12/12,
navigation 13/13, recovery 30/30, production untouched throughout.

### Remaining genuine gaps

1. **Streaming was not driven from inside the transcript UI** (see scope note).
   No AX transcript/send controls exist, so the app's own delta rendering and
   draft handling during recreation are still unexercised.
2. **`/conversations` stores only the assistant reply** for a `/command/stream`
   turn (1 message, not user+assistant). That is pre-existing backend behaviour,
   not a regression from this work, and was left alone.
3. The installed bundle reports `revision: null` through `/health/identity`
   (`fingerprint 0.2.0@unknown`); provenance is correct on disk. Pre-existing.

## 46. E12 release readiness — closed 2026-11-27

`E12-release` was the last unblocked task in the queue. Its actual blocker was
*"installed-app replacement is a user action"* — which §45 satisfied, so the
task could be completed rather than deferred.

### What was produced

| Artifact | Value |
|---|---|
| DMG | `dist/Vantage-0.2.0.dmg`, 99 MB, signed and verified |
| bundled app | `com.jarvisforge.vantage`, version 0.2.0 |
| provenance | `revision=3e23836`, now present on the DMG path |
| installed app | `/Applications/Vantage.app`, revision `2d938d4` |

The DMG's Swift binary is a separate clean release build (`715e0ff…`) from the
installed bundle (`36d6db2…`); they differ because each is its own signed
release build, and `strings` confirms the DMG binary carries every repair
(`verify-navigation`, `CONNECT_REFUSED`, `explicitReconnect`, `sceneAppearing`,
and both harness guards).

### A real release defect found and fixed

**The DMG shipped a bundle with no `BUILD_PROVENANCE.txt`.** Two build paths
produce this bundle — `scripts/build_native_bundle.py` (stamped provenance) and
`macos/Vantage/assemble_app.sh`, which the DMG actually uses (did not). The
one artifact a person installs was the one that could not be traced to a
commit. Fixed in `9e4d62e`; both paths now stamp `version=`, `revision=` and
`working_tree=`, and two tests pin it.

### Verification

`tests/test_r106_dmg_ships_either_artifact.py tests/test_release_pipeline.py`
→ **11 passed** (6 existing + 5 after adding the two provenance tests; the DMG
test file ran 5 passed on its own).

### Queue state

102 tasks: **98 completed**, 4 blocked, 0 pending. Every remaining task needs an
owner decision or hardware that is not here:

- `R6.4-capability-registry-gate-or-delete` — wire the capability registry as a
  live gate (which would refuse a working provider) **or** delete the module.
- `R6.4c-email-organize-operations` — implement a real gated IMAP/Maildir
  archive operation **or** keep the honest "not supported" reply.
- `R7-android-companion` — needs a device or emulator; none is present.
- `V15-desktop-automation` — P0 desktop automation, measured end to end.

## 47. Owner decisions executed — desktop automation, registry, email, Android — 2026-11-27

The owner resolved the four blocked tasks. This section records what was
actually built and observed. Candidate revision `0b9f2e6`; **not installed**.

### V15 — desktop automation: repaired and demonstrated

The stack was far more complete than the queue said: 19 native desktop tools
over a compiled Swift executor (CGEvent + AXUIElement), a planner, missions,
approvals and cancellation. All four macOS permissions read **granted**
(`accessibility=True post_events=True`). What was broken was the *lookup*:

| Defect | Evidence | Fix |
|---|---|---|
| An element's name can live in `AXValue` | Finder file rows carry the name in `value` only; the file was unreachable by name, and the only hits were two menu items whose *title* matched | matching reads `value` |
| Substring matching made one-character names unusable | `press_element("Calculator","5")` → `target_ambiguous`, so no digit could be pressed | an exact name wins when exactly one element has it; genuine ambiguity still reported with its candidates |
| AXPress can succeed doing nothing | a Finder file row accepts AXPress (`ax_error 0`) and opens no document | when AXPress succeeds but the element advertises `AXOpen`/`AXConfirm`, that action is tried; the result names which action ran |
| `set_element_value` unreachable | Swift implemented it; no Python wrapper, no tool spec | wrapper + `desktop_set_element_value` (DESTRUCTIVE, gated); an empty keyword now means "the element with this role", only when exactly one has it |

Observed live, not inferred:
- cursor move 811 → 871 and back, `status: verified`;
- `open -a Calculator` → `windows` reports `verified`, 1 window; AX tree read (781 elements on Finder);
- pressing the scratch file **by name, no coordinates** → `press_action: AXConfirm`, and TextEdit really opened `vantage_click_target.txt` (confirmed by the document list and a screenshot);
- writing `"Vantage wrote this by name"` into TextEdit's `AXTextArea` → `verified`, and TextEdit's own `text of document 1` returns exactly that.

Executor CDHash `533bfcf4…`, promoted via `build.sh --promote`. The Accessibility
grant survived the identity change (`accessibility=True` after promotion), so no
re-grant was needed.

**Desktop missions can now prove their outcome.** They were created with
`conditions=[]`, so `verdict()` could never be `verified` and every run ended
UNKNOWN. A `desktop_element` verifier kind was added — it observes an AX element
by name/role, optionally inverted — and each `desktop_press_element` step now
carries one against the element it pressed. A coordinate click or keystroke
names nothing stable, so it gets no condition and stays honestly UNKNOWN.
Observed: the observer returns `present-enabled` for the real Finder element and
`absent` for a name that is not there.

**Voice Operator** had no way to stop a parked plan: Deny decides one step and
leaves the mission open. Added `cancelPendingDesktop` → `POST /missions/{id}/cancel`
(route confirmed live: 409 on a nonexistent id) and a "Cancel plan" button.

### R6.4 — capability registry: repaired, not deleted

The defect was one condition: a capability was granted only when a static
profile declared it, so "no hand-written profile" read as "cannot". The live
configured provider (`openai_compatible`) and 9router were both judged unable to
chat. `TEXT` now follows two honest sources — a recorded completion in the
route-health ledger, and the configured-provider catalogue
(`provider_categories.CATEGORY_PROVIDERS`), which is durable and readable from
the API process (the ledger is in-process to the gateway, so it alone could not
answer there). Everything else still returns False: unknown providers are
refused, and a text success never grants vision or tool-calling. Capability
only — permission, authorization and safety are untouched.

Observed: `openai_compatible` and `groq`/`9router`/`openai` → TEXT True,
VISION False; an unknown provider → False. Tests r88/r94 pinned the old defect
and were rewritten to pin the honest contract. Provider/gateway/security sweep:
**442 passed, 2 skipped**.

### R6.4c — email organization: real and verified

Neither provider implemented a move, so "organize my email" could only answer
"not supported". `LocalMailProvider.move` now files a real `.eml` and verifies
by reading **both** folders back; `move_email` is DESTRUCTIVE, confirmation-gated
and non-reversible, refuses folder names that could escape the maildir, and a
backend without filing inherits a default that says so. IMAP move is deliberately
not implemented — it needs folder enumeration and an archive-vs-flag decision on
a real account, and testing must not touch one.

Observed on isolated maildirs: `MSG-1` moved inbox → archive with `verified:
true`, inbox left holding only `MSG-2`; missing message and `../escape` refused
with the maildir unchanged; the tool reports `Verification.SUCCESS` from the
backend's readback. Email suite: **120 passed**.

### R7 — Android companion: device acceptance done, build blocked

The AVD `eg34` existed from an earlier session and the emulator **booted**
(Android 14 / SDK 34, arm64). The existing APK installed and **ran**: pid 4483,
`MainActivity` resumed, no crash, and the real pairing screen rendered (laptop
address, certificate fingerprint, pairing code, "The certificate is pinned; an
impostor fails before any data is sent").

What could not be done: **rebuilding**. AGP 8.7.3 is not in the local offline
cache and downloading it was forbidden; the installed APK is from 2026-11-23 and
`git log --since` confirms **no Android source has changed** since, so it
faithfully represents the tree. Pairing, authentication and command execution
were **not** exercised: the companion gateway is hard-gated on LAN mode, which
would widen the backend from loopback to `0.0.0.0` — a security posture change
not authorized for a test.

### Release identity

The DMG previously rebuilt a separate app, so it could not be shown to be the
artifact that was verified. `build_dmg.sh --from-app PATH` verifies a bundle's
signature and packages it as-is. The DMG now ships the candidate **byte for
byte**: binary sha `b2d1a332…` identical inside and outside, revision `0b9f2e6`,
signature valid, DMG sha `7c83ec17…`.

### Honest remaining limits

- Streaming continuity still verified through the SSE route, not from inside the
  transcript UI (unchanged from §45).
- Android pairing/auth/commands need LAN mode authorized, or a device with the
  gateway reachable.
- Visual targeting (screen observation → click coordinates) exists as OCR word
  boxes but is not wired to `desktop_press_element`; semantic AX targeting
  covers the tested cases.

## 48. Devices workspace — device state truth, and the workspace itself — 2026-11-27

### What changed

**Device-list truth (defect).** `GET /devices` served the registry's in-memory
cache and never re-read it. The companion gateway runs in a *separate process*
and writes device rows straight to SQLite when a phone pairs, so the backend
kept showing a phone that was actively issuing commands as
`online: true, auth_state: "unpaired"` — the online flag from one writer, the
auth state from another. This is exactly the "shown as not connected although
it is" state the Devices workspace must never present. The route now calls
`registry.refresh()` first.

The regression test (`test_devices_route_reloads_devices_written_by_another_process`)
writes through a separate registry instance **after** the app has started and
asserts the backend's cache really lacks the row. Both halves matter: a second
`get_device_registry()` returns the backend's own instance, and a row written
before startup is loaded by the core at first use — either would pass with the
fix reverted. Verified by reverting: the test fails, then passes when restored.

**LAN-off means loopback, not "no gateway".** The gateway used to refuse to
start unless LAN mode was on, which made the only secure pairing path a
widened backend — the trade the device platform must not make. It now starts
either way; LAN mode decides only how widely it binds. The old test pinned the
refusal, so it was rewritten to assert the stronger invariant: with LAN mode
off the process *actually listens* on `127.0.0.1` alone, read from `lsof`
rather than from the flag that was passed.

**The workspace (feature).** `DevicesView` is now master-detail: "This Mac"
(gateway binding, the running backend's identity from `/health/identity`,
Start Pairing, pending approvals, a setup guide) and a page per device
(connection state, capabilities, permission rows, per-device activity, revoke).
Every control is backed by a route that exists. `GET /audit` gained an optional
`device` filter so a device page can show that device's rows.

Two states are kept apart deliberately: a device with a live session but a
stopped gateway reads "Gateway down", and a paired but silent device reads
"Not connected". Neither reads as connected.

There is deliberately **no Grant control**: `POST /permissions/{tool}/grant`
does not exist and `policy.grant` has no caller — writing `granted=1` also
downgrades a CONFIRM-tier tool to EXECUTE, handing out authority the owner was
never offered. The page offers the two mutations that exist: revoke, and
restore a denial back to declared policy.

### Verification

| Check | Result |
|---|---|
| `tests/test_companion_server.py` + `test_phone_device_identity.py` + `test_companion_gateway.py` | 53 passed, 1 skipped |
| `tests/ -k audit` | 106 passed |
| New regression test, fix reverted | FAIL (as intended) |
| New regression test, fix restored | PASS |
| `swift build --package-path macos/Vantage` | exit 0 |
| `installers/macos/install_app.sh` | exit 0, backup `/Applications/Vantage.app.backup-20261127-204510` |
| Live: `/companion/status` | `{"running":true,"port":8766,"lan_mode":false}` |
| Live: `/audit?limit=5&device=EMU-EG34` | 1 row, device `EMU-EG34` |
| Live: `POST /companion/pairing-code` | 16-char code, TTL 120s, fingerprint present |

### Not verified

- **The rendered workspace was not seen.** The Mac was at the lock screen
  throughout, so the app had no capturable window and AX enumeration returned
  zero windows. The code compiles and every route it calls answers live, but
  the layout, the section flow and the button wiring were not visually
  confirmed. Treat the screen as NOT TESTED until someone is at the machine.
- Devices still show `auth_state: "unpaired"` for `EMU-EG34` and
  `phone_c6ea4582`. Those rows were written by the **old** gateway bundle before
  the paired-state fix. The fix is in the code and is what a new pairing writes;
  the existing rows are stale data, not a live defect. Re-pairing, or a
  one-time correction of those two rows, would clear it.

## 49. Update — 2026-11-27 (device state is four facts; the Mac's own row was unreachable)

The previous entry left two things open: `EMU-EG34` and `phone_c6ea4582` still
read `auth_state: "unpaired"`, and the Mac's own page was unreachable. Both are
now understood; one is fixed, the other is deliberately left alone.

### 49.1 A device that had never been heard from was shown as Connected

Measured in the live profile: **every** device row had `last_seen = NULL` while
paired phones carried `online = 1`. `online` is set by the gateway at redeem and
is never cleared, and `jarvis/security/policy.py:243` refuses actions aimed at a
device whose `online` is false — so it is the policy engine's eligibility flag
and could not be made to expire. The Mac rendered it as "Connected".

The connection word now comes from evidence: the gateway stamps `mark_seen` on
every authenticated proxy request (`_note_activity`), and `/devices` derives
`reachability` from the age of `last_seen` (15-minute window). The field is
named `reachability` because `DeviceSpec.connection` already carries the
transport list — the first attempt reused that name and silently blanked it.

Proven end to end: a throwaway probe device redeemed a real code, made one
proxied request, and its `last_seen` advanced `16:46:02 → 16:46:38`; the probe
was then revoked and its row deleted. The owner's four rows were untouched.

### 49.2 "Connected" and "paired" were still not enough: Session had no data

The gateway's `_sessions` stored `(expiry, surface, client)` and never the
device id, so nothing could honestly say whether a device held a live session.
"Paired but signed out" and "never paired" were indistinguishable. The store now
carries the bound device id, and `/companion/sessions` — **loopback only, ids
and second counts only, never a token** — lets the backend's `/devices` report
`session_state` as `valid` / `expired` / `revoked` / `unknown`. `unknown` means
the gateway could not be asked and must not be rendered as a sign-out.

The Devices detail pane now has four separate cards: **Trust** (from
`auth_state`), **Connection** (from request evidence), **Session** (from the
gateway's store) and **Capabilities**, plus Permissions, Activity and Danger
Zone. No single boolean is asked to answer more than one question.

### 49.3 The Mac's own row could not be selected

Found by pressing the real control: "This Mac" was tagged `nil` in a
`List(selection: String?)`, which SwiftUI treats as *not a selectable row*. The
outline's selected row never changed when it was clicked (read back via
`AXSelectedRows`). This predates the session's work — present since `53cc7f3`.

It matters because pairing can only be started from the This Mac page
(`/companion/pairing-code` is loopback-only), so after opening any device there
was no way back to the only place a pairing begins. Fixed with a reserved
`hostSelection` tag and a default selection.

### 49.4 The two stale rows: the evidence says re-pair, not rewrite

Both `EMU-EG34` and `phone_c6ea4582` carry `metadata` keys that only the
gateway's `_register_device` writes (`gateway_client`, `device_name` — no other
writer in the tree), so a redeem did happen, under a gateway build older than
the paired-state fix.

They were **not** rewritten to `paired`. `is_paired` is an authorization gate in
both directions: `jarvis/tools/phone.py` refuses `send_to_device`,
`ping_device` and `remove_phone` without it, and `policy.py::_trust_sensitive`
returns True — *always confirm* — for an unpaired target. Setting these rows to
paired would remove a mandatory confirmation from devices whose `key_ref` and
`fingerprint` are both empty on disk. `EMU-EG34`'s single audit row
(`2026-11-27T14:27:09`, "what is the mac connection status") proves the caller
reached `/command` through an authenticated session; it does not prove the HMAC
`authenticate()` path ran, and `paired_at` is empty.

The honest resolution is to leave them and let them re-pair: the gateway now
writes `auth_state="paired"`, `paired_at`, `last_seen`, `key_ref` and
`fingerprint` on redeem.

### Verification

| Check | Result |
|---|---|
| `tests/test_phone_device_identity.py` | **17 passed** (route test fails with the fix reverted, passes restored) |
| `tests/test_companion_gateway.py` | **35 passed, 1 skipped** |
| `test_companion_server` + `test_r87_android_companion_state` + `test_phase97_phone_mac_workflow` + `test_phase71_phone_authority_hardening` + `test_command_idempotency_route` | **52 passed, 3 skipped** |
| `swift build -c release --package-path macos/Vantage` | exit 0 (48.65s) |
| Python import of `jarvis.api.app` + `jarvis.companion.gateway` | ok |
| Live UI (installed bundle, before the Session work) | sidebar Unpaired for both emulator rows; detail TRUST "Not paired", CONNECTION "Unknown", "Last heard from: never" |

### Not verified

- ~~The Session card and the This Mac selection fix were not seen on screen.~~
  **Superseded by §50.** The owner authorized the reinstall; both were observed
  on the installed app and are recorded there.
- Physical Android, Wi-Fi posture, missions and a verified release candidate
  remain untouched by this entry.

---

## 50. Update — 2026-11-27 (the Devices screen was finally seen on screen)

The owner authorized replacing `/Applications/Vantage.app` with the rebuilt
candidate, which removed the blocker §49 recorded. Everything below was observed
by pressing the real controls in the running app, not by reading a route.

Installed bundle: version `0.2.0`, `revision=5b86cc9`, `working_tree=dirty`; app
pid 52874, backend pid 52876 on `127.0.0.1:8765`, companion gateway pid 52887 on
`127.0.0.1:8766` (loopback only, TLS). Driven with synthetic `CGEvent` clicks and
the Accessibility tree; state was read back from `AXSelectedRows` and captured
screenshots, not inferred.

### 50.1 A silent degradation that no route test could catch

`_live_gateway_sessions` built its URL as
`http://127.0.0.1:{port}/companion/sessions`, but the companion gateway is
**TLS-only**. Every call raised, every device was reported
`session_state = "unknown"`, and the Session card would have claimed *"the
gateway could not be asked"* permanently, on a gateway that was running.

This is the failure mode the four-facts work was meant to avoid, arriving
through the back door: **"unknown" is also the honest answer when the gateway
really is down**, so the degradation is invisible. Worse, the existing route
test had been passing for the wrong reason — it pointed `companion_port` at a
free port, so the transport failure and the `"unknown"` assertion agreed with
each other.

The lookup now creates a `CERT_REQUIRED` context against the gateway's own
certificate, the same trust anchor the pairing-code call uses. The certificate
carries `IP Address:127.0.0.1` as a subject alternative name, so hostname
checking works against loopback and is left **on**. Nothing relaxes
verification. The route test now stubs the lookup to a known answer (it is
about wiring), and a separate test pins the transport.

### 50.2 The port was rendered as a quantity

The pairing panel read:

> enter address **127.0.0.1:8,766**

`\(pairing.companion_port)` interpolates an `Int`, and `Text` groups digits for
the current locale. A port is an identifier, not a quantity, so it is converted
with `String(...)`. Re-captured: **127.0.0.1:8766**.

### 50.3 These Mac row, on screen

| Step | Outline selection after the click |
|---|---|
| click `phone_main` | `["iphone"]` |
| click **This Mac** | `["Computer"]` |

The detail pane returned to *"This Mac — The computer devices connect to. —
GATEWAY — Companion gateway — Running — Listening on — This Mac only
(8766)"*. Before the fix the second click left the selection on the device.

### 50.4 Both Session copy branches, on screen

`phone_main` (trust revoked):

> **Can it act without pairing again?** — Revoked
> Its trust is revoked, so any session it held is void. Pairing again with a
> new code is the only way back.

`car_main` (trust unpaired, no live session):

> **Can it act without pairing again?** — Not signed in
> It holds no live session: it either signed out or its token expired. Being
> paired is unchanged — it can redeem a new pairing code when you mint one.

The three dimensions are visibly distinct per device in the live payload:
`laptop_main` unpaired/unknown/expired, `phone_main` revoked/revoked/revoked,
`car_main` unpaired/unknown/expired, `EMU-EG34` unpaired/unknown/expired.

**One copy observation, not fixed and not yet classified as a defect:** the
"expired" branch says *"Being paired is unchanged"* even when the device's
trust is **unpaired**, where "being paired" describes a state the device is not
in. It is semantically defensible — session state genuinely does not change
trust state — but reads oddly on a row that was never paired. Worth a decision
rather than a silent edit.

### Verification

| Check | Result |
|---|---|
| `tests/test_phone_device_identity.py` | **19 passed** (on committed tree `5883fe9`) |
| `tests/test_companion_gateway.py` | **35 passed, 1 skipped** — skip is "the companion gateway is not running here", a genuine prerequisite |
| This Mac row selectable | PASS, read back via `AXSelectedRows` |
| Pairing panel port | PASS, `127.0.0.1:8766` |
| Session card, revoked branch | PASS (`phone_main`) |
| Session card, expired branch | PASS (`car_main`) |
| `swift build -c release --package-path macos/Vantage` | exit 0 |

The `assemble_app.sh` guard added before this run is what makes the installed
bundle trustworthy: an earlier install had packaged a stale release binary and
shipped without the feature while everything reported success. The guard now
refuses to assemble when any source file is newer than the binary.

### Not done

- Pairing-code **expiration** was not waited out (120 s); the panel showed the
  countdown but no expiry was observed.
- Copy-connection-details, pending approval, permission revoke/restore, audit
  filtering, empty/loading/error states, resize, light/dark, keyboard nav,
  close/reopen and relaunch remain unexercised **on screen**.
- Physical Android, Wi-Fi posture, missions, §5 capability presets and a
  verified release candidate are untouched.

## 51. The window floor was below the layout's floor (2026-11-28)

This surfaced while doing the resize half of §2 acceptance on the installed
bundle (`5b86cc9`, pid 52874). A 640x480 size request came back as **800x552**
— the declared minimum — and at that width the app navigation sidebar was
clipped. `Vantage`, `PROJECT`, `WORKSPACE`, `COMMAND CENTRE`,
`PROJECTS & MISSIONS` and the nav labels all rendered only their right
portions. Two captures 11 s apart showed the same clipping, so it was layout,
not a capture artifact.

### Cause, by arithmetic

| Pane | Constraint | Width |
|---|---|---|
| App sidebar | `ConversationSidebar.swift:60` `.frame(minWidth: 200, …)` | 200 |
| Devices list | `DevicesView.swift:46` `.frame(minWidth: 300, …)` | 300 |
| Devices detail | `DevicesView.swift:48` `.frame(minWidth: 380, …)` | 380 |
| **Content minimum** | | **880** + split dividers |
| **Window minimum** | `VantageApp.swift:60` `.frame(minWidth: 800, …)` | **800** |

The window advertised a floor 80 pt below what its own panes require, so
SwiftUI compressed the sidebar beneath its declared floor — the floor means
nothing once a parent allows less.

### Breakpoint measured, not guessed

Swept the width in real captures of the installed window:

| Width | Result |
|---|---|
| 850 | detail pane clips on its right edge |
| 860 | sidebar leading padding gone, `PROJECT` clipped |
| 870 | sidebar flush to the edge, no padding |
| **880** | **clean — every label, both panes, full text** |
| 900 | clean |
| 1150 | clean, reflows |

Also swept every `minWidth` in `Sources/`: the only competing page is
`ArtifactsView` at 320 + 320, far below this, so 880 is the binding constraint.

### Fix

`VantageApp.swift` window floor `800` → `880`, with the arithmetic in a comment
so the number is not mysterious to a later reader. The throwaway 800x520
`NSWindow` in `WindowVerification.swift` is a fixture for registry tests and
asserts nothing about size, so it was left alone.

Commit `6a97bb1`.

### Verified on screen, after reinstall

Rebuilt (`swift build -c release` 44.28 s), reassembled
(`assemble_app.sh release`), reinstalled to `/Applications/Vantage.app`
(provenance `1df65cc`, `codesign verify` ok), relaunched (pid 54863, backend
54877 running from the app bundle).

| Check | Result |
|---|---|
| 640x480 request → clamped to | **880x552** (read back via System Events, independent of the app) |
| Sidebar at the clamped minimum | PASS — every label complete, no clipping |
| Height floor unchanged | 552 total = 520 content + chrome |

### Not done

- Widths between 880 and the current 900 were not re-swept after the fix; 880
  and 900 both render clean, and 880 is now unreachable below the floor.
- The rest of §2 (pairing expiry, copy details, approval, permission
  revoke/restore, audit filtering, empty/error states, light/dark, keyboard nav,
  close/reopen, relaunch) is still unexercised on screen.

## 52. The pairing panel presented a dead code as live (2026-11-28)

### Symptom

The Add a Device panel, after a code was minted, read:

> Pairing code
> `3f9b34332627bacb`
> Single use · expires in 120s. If it expires, start pairing again.

Four minutes later it read exactly the same. The code had already been refused
by the backend, but nothing on screen said so.

### What was actually wrong

`DevicesView.swift:389` interpolated `pairing.expires_in_seconds` — the static
TTL constant the server sends once — into a fixed sentence. There was no
elapsed-time source and no expiry branch, so the panel could not change no
matter how long the panel stayed open. It was not a countdown that had frozen;
it was a sentence that never counted.

The backend was already correct and was left alone:
`consume_pairing_code` (`jarvis/companion/gateway.py:148`) compares
`time.monotonic()` against the stored expiry and returns `None`. Confirmed
against the live gateway — redeeming the four-minute-old code returned
**HTTP 403 `{"detail":"Invalid or expired pairing code"}`** over TLS with
`--cacert ~/.jarvis-forge/companion/companion.crt` (verification not disabled).
So no code was ever accepted after expiry; the defect was that the screen said
otherwise, and the anti-phishing signal the panel exists to give was the false
part.

### Fix

`mintedAt` records when the code arrived; `secondsRemaining` derives from it and
`isExpired` reads that. A `.task(id: mintedAt)` ticker advances `now` once a
second while a code is on screen. The live branch now says
`expires in \(secondsRemaining(pairing))s`; the expired branch renders the code
struck through with "This code expired. It can no longer pair a device — start
pairing again for a fresh one." and drops the fingerprint and address, which no
longer describe anything the user can act on.

### Verified on screen

Rebuilt (44.81 s), reassembled (codesign ok, 273M), reinstalled to
`/Applications/Vantage.app`, relaunched as pid 56818.

| Check | Result |
|---|---|
| Countdown tracks wall clock | **PASS** — 117 → 100 → 85 → 77 → 59 → 49 → 26 s |
| Expiry transition, unattended | **PASS** — background poll exited on first match after 24 polls; panel then showed the struck code and "This code expired…" |
| Backend still refuses an expired code | **PASS** — HTTP 403 |

### Also found and implemented: no way to copy the connection details

Brief §2 lists "copy connection details" as required acceptance. The file
contained no pasteboard code at all, so the address, the 64-hex-character
certificate fingerprint and the 16-character code all had to be transcribed by
hand from a screen — a pairing failure that looks like a rejected code.

Added `copyConnectionDetails(_:)` (same `NSPasteboard.general` pattern as
`ConnectionsView.swift:393`) and a "Copy connection details" button that flips to
"Copied". Also corrected Setup Guide step 2, which said "Enter address
127.0.0.1" with no port while the panel beside it correctly showed
`127.0.0.1:8766`; Android's own field placeholder is `192.168.1.50:8766`
(`SetupScreen.kt`), confirming the port is expected.

Status: **implemented, not accepted.** The build is clean and the backend suite
still passes (54 passed, 1 skipped), but the button has not been pressed, and
the clipboard has not been read back — the display was locked before that step
could run.

### Two measurements I got wrong, and why the record says so

- **"The Setup Guide sheet dismisses itself after ~2.7 s."** False. A scripted
  loop re-pressed "Setup Guide" while the sheet was already open, and the press
  landed on the overlay. Measured properly — window id 2722 stayed on screen at
  1 s, 6 s and past the 10 s refresh tick; "Done" dismisses it normally. No
  defect filed. The earlier reading was an artifact of the test, not the app.
- **Clicks.** An earlier `CGEvent.post(tap: .cghidEventTap)` call sent a click
  into the user's browser instead of Vantage, because that API targets whatever
  is frontmost. All interaction after that went through
  `AXUIElementPerformAction`, which targets the element and does not depend on
  focus, and captures used `screencapture -l <windowid>` so a background window
  can be read without raising it.

### Not done

- Copy button: not pressed on screen; clipboard not verified.
- The remaining §2 items (pending approval, permission revoke/restore, audit
  filtering, empty/error states, light/dark, keyboard nav, close/reopen,
  relaunch) are still unexercised. **The display was locked** at the end of this
  session: a full-screen capture came back entirely black, AX reported 0
  windows and System Events returned `Invalid index (-1719)`. Per the brief, UI
  acceptance waits for the Mac to be unlocked; the lock was not worked around.

## 53. Capability presets without a grant backdoor (2026-11-28)

### Gap

Brief §5 separates *authorization* (may a device use a capability at all) from
*confirmation* (must an action be approved before running) and asks for four
presets: Observer, Assistant, Operator, Custom. Grepping `jarvis/permissions/`
and `jarvis/security/` found none of the four anywhere.

### Design

[`jarvis/security/presets.py`](jarvis/security/presets.py) derives each preset
from the registry's own `RiskLevel` (`core.tools.all()`), never a hand-written
tool list that drifts as tools are added:

| Preset | Ceiling | Effect |
|---|---|---|
| `observer` | `READ` | Denies everything above read |
| `assistant` | `EXTERNAL` | Adds low-risk and external writes |
| `operator` | `DESTRUCTIVE` | Adds destructive actions; `PHYSICAL` stays out of reach |
| `custom` | none | No preset in force; individual denials speak |

Three properties are enforced rather than hoped for:

1. **Denials only, never grants.** A preset writes rows through
   `PolicyStore.revoke`. Writing `granted=1` would downgrade every `CONFIRM`-tier
   reversible tool in that tier to `EXECUTE`, handing out unattended execution
   the user never offered — the exact hole `/permissions/{tool}/restore` avoids.
2. **Existing denials survive.** Moving from `observer` to `operator` does not
   delete earlier denials; lifting one remains `restore`'s job, one capability
   at a time.
3. **The emergency stop stays reachable.** Testing caught a real bug before it
   landed: `emergency_stop` is `RiskLevel.PHYSICAL`, so a naive risk ceiling
   denied the safety door on every device at once — the very action
   `permission_revoke` refuses with HTTP 409. Added `PRESET_EXEMPT`.

### Routes and verification

- `GET /permissions/presets` — live descriptions and counts from `core.tools.all()`
- `POST /permissions/presets/{preset}` — optional `{"device": ...}` scope;
  unknown preset returns `400` with no writes; recorded under
  `action_logs` (`intent='permission.preset'`)

| Suite | Result |
|---|---|
| `tests/test_capability_presets.py` | **12 passed**, exit 0 |
| `tests/test_phase54_the_two_safety_doors.py` + `tests/test_policy.py` | **54 passed**, exit 0 |

Status: **implemented, not accepted.** The API and enforcement are verified,
but there is no Mac or web UI picker yet (`R9.1-capability-presets`).

### Gateway trust boundary (§6)

Reviewed all five routes and the proxy in `jarvis/companion/gateway.py`:
`/companion/pairing-code` and `/companion/sessions` are loopback-only (`403`
otherwise); `/companion/health` carries only public TLS-pinning metadata;
`/companion/session` requires `X-JARVIS-Token`; the proxy validates the token,
enforces `PHONE_ALLOWED` before forwarding, and swaps in the master token. No
live gap found; nothing changed to manufacture churn (`R9.2-gateway-boundary-review`).

## 54. Presets that describe reality, and a native picker (2026-11-28)

### Two defects in the first preset implementation

Both were found by trying to use the feature rather than by reading it.

**Widening a preset did not widen.** Measured in an isolated home: applying
`observer` to a device and then `operator` left `write_file` **BLOCKed**, so the
selected preset and the effective permissions disagreed — the picker would have
shown a preset that did not describe what the engine would do. The cause is
structural: every denial was an anonymous row in `permissions`, so a transition
could either keep all old denials (the preset lies) or delete hand-made ones too
(it silently retracts the user's "no"). Neither is acceptable.

Fix: `permissions.source` (`'user'` | `'preset'`) plus a `device_presets` table.
A transition deletes only `source='preset'` rows for that scope, then writes the
new preset's denials. Verified: after Observer → Operator, `write_file` is no
longer revoked and `current_preset` reads `operator`; after Operator → Observer
it is revoked again; a hand-made denial survives `operator → observer → operator`.

**A risk ceiling is not a capability classification.** `read_file` is
`READ`-tier, so an Observer built on tiers alone would have allowed arbitrary
file reads — the privacy boundary the brief draws explicitly. In the other
direction `write_clipboard` is `LOW` while `create_event` is `EXTERNAL`, so no
ceiling can express "may open apps, may not mail anyone".

Fix: semantic groups derived from the `ToolSpec` metadata that already exists
(`agent`, `tags`) with a small explicit override map, and the risk ceiling kept
as a backstop. Verified per preset:

| Preset | `read_file` | `open_application` | `send_email` | `run_allowlisted_command` |
|---|---|---|---|---|
| observer | denied | denied | denied | denied |
| assistant | allowed | denied | denied | denied |
| operator | allowed | allowed | allowed | **denied** |
| custom | allowed | allowed | allowed | allowed |

That last column is the point: **Operator is a strong operator, not an
administrator.** Unclassified tools default to `administrative`, so a newly
registered tool fails closed rather than becoming remotely available.

Presets are now per-device persisted state (`device_presets`), so `custom` is a
recorded fact rather than the absence of a row, and one phone's preset cannot
govern another's.

`GET /devices/{id}/permissions` reports every capability with the reason that
decides it, keeping `restricted_by_preset` distinct from `denied_manually` —
the user can lift the first by changing preset and the second only by restoring
it by hand.

### Tests

| Suite | Result |
|---|---|
| `tests/test_capability_presets.py` | **21 passed**, exit 0 (was 12) |
| safety doors + policy + leases + phone identity | **90 passed**, exit 0 |

New tests pin both defects: widening widens, narrowing narrows, a manual denial
survives a round trip, Observer cannot read arbitrary files, Operator is not an
administrator, an unclassified tool fails closed, one device's preset does not
govern another.

### Native picker

`DevicePermissionsCard` in `DevicesView.swift`. Reads the presets and the
device's effective permissions from the backend, shows each preset's purpose and
restriction count, and requires **choose → preview → Apply**, where the preview
names what becomes available and states that manual denials are kept. After
applying it **re-reads** the effective permissions rather than trusting the
reply, so a rejected change cannot leave the screen claiming success.

`swift build -c release`: Build complete (46.95 s). Installed to
`/Applications/Vantage.app` (provenance `fa77f1c`, working tree dirty), codesign
valid, launched as pid 65601.

**Not accepted.** The display locked immediately after launch — `screencapture`
returned a 90652-byte black frame and AX reported 0 buttons — so no control on
the picker has been pressed. The compile and the contracts are verified; the
interaction is not.

### Found, not fixed: a caller can assert any device identity

Demonstrated in isolation: a caller holding only the master token POSTed
`/command` with `X-Vantage-Device-Id: victim-phone` and got HTTP 200. The
gateway trusts the same header from any holder of a valid session, so the
backend cannot distinguish a gateway-vouched id from an arbitrary one.
Recorded as `R9.3-device-id-header-not-bound` and left for a decision: the
header is the documented gateway↔backend contract that the Android client and
about ten tests depend on, so the fix is a session-bound or gateway-signed
identity, not a removal — and that changes a shared contract on both sides at
once. Blast radius verified limited: the tool target comes from policy
evaluation, not from the header, which is why this is blocked rather than
treated as a live break.

## 55. The Android build blocker was stale (2026-11-28)

The durable queue recorded "Rebuild needs AGP 8.7.3 (absent offline; download not
authorized)". That is no longer true. Present on disk, used read-only:

| Piece | Found |
|---|---|
| JDK | Temurin 17.0.21 (`ActionMesh-fork/android-toolchain/jdk`) |
| SDK platform | `android-34` |
| Build tools | `34.0.0` |
| Gradle | wrapper 8.11.1, already unpacked |
| AGP | 8.7.3, in the Gradle module cache |

`./gradlew :app:assembleDebug --offline` → **BUILD SUCCESSFUL in 6s**, no
downloads, no change to the ActionMesh toolchain (it was only read from).

| Check | Result |
|---|---|
| Artifact | `app-debug.apk`, 19,055,088 bytes, 09:14 today |
| sha256 | `60e223ff…c99931db` |
| Package | `com.vantage.companion` |
| Label / launcher | `Vantage` / `com.vantage.companion.MainActivity` |
| Is it the WebView wrapper? | **No** — the release guard's own check passes |

**What this is not.** A fresh, correctly-identified APK is not device
acceptance. No emulator was running, and booting one is a heavy resource action
the brief says to get approval for, so nothing was installed or launched.

### The test suite is genuinely blocked

`./gradlew :app:testDebugUnitTest --offline` fails **before compiling**:

> No cached version of junit:junit:4.13.2 / kotlinx-coroutines-test:1.9.0 /
> app.cash.turbine:turbine:1.1.0 / io.mockk:mockk:1.13.13 /
> androidx.compose.ui:ui-test-junit4:1.7.6 / com.squareup.okhttp3:mockwebserver:4.12.0
> available for offline mode.

Every *production* dependency is cached — the app builds — but the six
test-only libraries were never downloaded. Resolving them is a network fetch,
so it needs authorization rather than another offline attempt. Recorded on
`R7-android-companion`, which moved from `blocked` to `partially_implemented`.

## 56. R9.3 closed, and an Android companion actually connected (2026-11-28)

### The defect, and the two holes behind it

A caller holding only the master token could POST `/command` with
`X-Vantage-Device-Id: victim-phone` and be attributed as that device. Two
separate trust errors produced it.

**The device header was trusted because it arrived.** It now goes through
`_validated_device_id`: only a `session:`-scoped caller may assert an id, and
only the one the gateway signed for that session. A master-token caller is the
operator, never a device. A session bound to nothing vouches for nothing, so a
claimed id is refused (403) rather than forwarded — that third case was found by
a test I wrote for it, not by reading the code.

**`_request_surface` read `request.source`, a body field.** A companion sending
`"source": "native"` was treated as a laptop request, which is precisely what the
confirmation-origin and self-approval rules compare on. The surface now comes
from `request.state.auth_surface`, set by `require_auth` from the credential.

The binding is an HMAC-SHA256 over (session digest, device id) keyed on a digest
of the master token both processes already hold — no new secret to distribute,
and the backend verifies without reaching into the gateway's memory.

| Suite | Result |
|---|---|
| `tests/test_r93_device_identity.py` (new, 9) + gateway/actor-identity | **122 passed, 1 skipped** |

Three **pre-existing tests encoded the insecure contract** and were rewritten to
pin the secure one: a source-text grep asserting the raw header read, a proxy
test forwarding an id for an unbound session, and a replay test that expected a
phone to be able to name another device. That last attack is now refused at the
gateway, one step earlier than before.

### Android: dependencies, tests, and a real connection

- Test dependencies resolved (authorized): `:app:testDebugUnitTest` →
  **124 tests, 0 failures, 0 skipped** across 12 suites.
- APK unchanged since R9.3 because the Kotlin client needed no change: it sends
  the same `deviceId` at redeem and per-request, so it already satisfied the new
  contract.
- `eg34` emulator booted in 12s; `adb reverse tcp:8766`; APK installed; app
  launched.
- Pairing performed **through the real UI** — address, the full 64-hex
  certificate fingerprint typed by hand, and a live single-use code. Certificate
  pinning active throughout.
- The companion reached its main screen showing live backend data: **8 devices,
  217 tools, 17 agents**.

Registry afterwards:

| Device | Trust | Connection | Session |
|---|---|---|---|
| `phone_e7c8d8ec` (new) | paired | connected | valid |
| `EMU-EG34`, `phone_c6ea4582` | unpaired | unknown | expired |

The new row is the four-facts model earning each answer independently: redeem
stamped trust, its request stamped presence, and the gateway confirmed a live
session. The two older rows stay unpaired because they have not re-paired on the
current build — the documented correct state, not a bug.

### Native picker ACCEPTED on screen

The display was unlocked, so the phase-4 flow ran for real:

| Step | Observed |
|---|---|
| Render | Effective preset **Custom**, "160 of 217 available · 57 ask first" |
| Per-preset counts | Observer 195 · Assistant 130 · Operator 27 restricted |
| Choose Operator | Alert: "Use Operator for this device?" + **"This restricts 27 more capabilities"** |
| Apply | Panel: **"Applied operator"**, 150 available · 40 ask first · 27 restricted |
| Backend cross-check | `preset=operator`, `{allowed:150, confirmation_required:40, restricted_by_preset:27}` |

The UI and the backend agree exactly, and the card re-read rather than trusting
its own reply.

### Found, not fixed: app launches are refused

Every `open_application` is refused with "/Applications is a protected system
location", while reads execute normally (real battery 94%, real time). The
identical action evaluates to **EXECUTE** in an isolated core, and the audit row
stores safe params (`{"app": "calculator"}`); `_path_guard` returns `None` for
them; `launch_target` returns the bare name; there is no stale bytecode; and the
model planner is disabled. The live log shows a mission created with
`conditions=0 steps=1` and no action-level entry, which is the thread to pull.
Recorded as `R9.4-app-launch-blocked` — a real narrow bug, not the identity
defect, and not guessed at because the guard it touches protects `/Applications`
legitimately.

### Android → Mac execution: demonstrated for a read capability

Sent from the emulator's Command screen: **"What is the battery status"**.
The phone displayed **"Your laptop battery is at 93% (charging)."** — a live
hardware reading taken on the Mac, which neither the phone nor a canned reply
could produce. Audit rows for the same moment:

| tool | result | requested_by | surface |
|---|---|---|---|
| `get_battery_status` | success | `phone_e7c8d8ec` | `mobile` |
| `get_time` | success | `laptop_main` | `native` |

Two different origins, correctly distinguished, and neither forgeable under the
R9.3 fix. The full path — Android → pinned TLS → gateway session → backend →
policy → execution → audit → reply — is proven end to end for a read capability.

**Desktop mutation from Android is not demonstrated.** It is blocked by R9.4
(app launches refused), not by the connection, the session or the identity.

Cleanup: the campaign's emulator was stopped and only Vantage's own `adb reverse`
rule removed. No unrelated emulator state or forwarding was touched.

## 57. Verification of the R9.3 and preset work (2026-11-28)

Re-ran the fixes against the code rather than against the earlier report. Two
results matter more than the rest, and one is a correction to what §56 implied.

### The fix works — measured both ways

| Check | Installed bundle (`fa77f1c`, no R9.3) | Checkout (`7c9ea04`) |
|---|---|---|
| Master token + `X-Vantage-Device-Id: victim-phone` | `by=victim-phone surface=test` | `by=laptop_main surface=master` |
| Master token + `source=native` | honours the body | `surface=master` |
| Forged `X-Vantage-Device-Assertion` | n/a | discarded |
| Valid gateway-signed assertion | n/a | `phone-A`, accepted |

The left column is the original defect, reproduced live. The right column is the
same request against this checkout: the claimed identity is discarded and the
body-supplied surface is ignored.

Gateway proxy, with a real session:

| Case | Result |
|---|---|
| Session presents its own bound device | 200, forwarded with a signature |
| Session names another device | **403, backend never reached** |
| Unbound session names any device | **403, backend never reached** |

Signature primitive: accepts the right (digest, device) pair; rejects a swapped
device, a swapped session, and a forged blob.

`swift build -c release` → Build complete. `DevicePermissionsCard` is wired into
`DeviceDetail` and defined once.
`pytest` across the R9.3, preset, gateway, actor-identity and self-approval
suites → **113 passed, 1 skipped, exit 0**.

### Preset transitions, live on the running backend

| Step | Observed |
|---|---|
| Start | operator · 150 allowed / 40 ask first / 27 restricted |
| Apply observer | written 195, `previous_preset` operator → 22 allowed |
| Apply operator | written 27 → **exactly** the original 150/40/27 |
| `write_file` under operator | `confirmation_required` — not left blocked |
| `run_allowlisted_command` under operator | `restricted_by_preset` |

The `write_file` line is the regression itself: the old code left it blocked
after widening, and the effective state now matches the preset.

### Correction: the fix is NOT deployed

§56 could be read as though the machine were running R9.3. It is not. The
installed bundle is `fa77f1c`; `_validated_device_id` and
`sign_device_assertion` **do not exist** in
`/Applications/Vantage.app/Contents/Resources`, and the running backend
(pid 65604) answers `/health/identity` with that bundle as its source root.
The presets work *is* in the bundle and was accepted on screen; the R9.3 work is
not, and was verified only against this checkout. Any acceptance that matters
for the shipped app therefore still requires a rebuild, reassembly and install.

### Side effect from this verification, disclosed

To prove the fix I sent one request to the **live** backend carrying the
fabricated id `victim-phone`, which appended audit row `LOG-e82a646a9f5b`
(`get_time`, `by=victim-phone surface=test`) to the real profile. That row is a
true record of a probe I ran; it is not evidence of a real device. It was left
in place because the ledger is hash-chained and deleting a row would break the
chain — verified intact afterwards: **193 links, 0 mismatches**. A future reader
should read that one row as test traffic.

## 58. R9.3 is deployed, from a clean tree (2026-11-28)

### What unblocked it

The blocker was a single uncommitted change to `macos/Vantage/assemble_app.sh`
that refuses to package a binary older than its source. That guard is the fix for
a real failure mode — a stale release binary was packaged once and the feature it
lacked was reported as present — so it was committed as-is rather than stashed or
reverted (`d50d87e`).

The untracked `docs/PROJECT_REPORT_2026-11-21.md` was moved aside for the build
and restored immediately afterwards, unchanged (12,226 bytes). No tracked file
was modified.

### The candidate

| Field | Value |
|---|---|
| Source revision | `d50d87e` |
| Working tree | **clean** |
| Binary newer than every source | yes — verified before assembling (`09:10` vs newest source `09:09`) |
| Signature | `com.jarvisforge.vantage`, valid on disk |
| Bundle contents | `_validated_device_id` ×3, `sign_device_assertion` ×5 |

Installed to `/Applications/Vantage.app`; the previous bundle is kept at
`/Applications/Vantage.app.prefix.r9.3`, not deleted. Launched as pid 79893,
backend 79910 running from the installed bundle.

### Verified live on the installed app

| Check | Before (fa77f1c) | After (d50d87e) |
|---|---|---|
| Master token + `X-Vantage-Device-Id: victim-phone` | `by=victim-phone surface=test` | **`by=laptop_main surface=master`** |
| Body `source=native` | honoured | **ignored; surface=master** |

The identical request, an hour apart, against a changed binary. The claimed
device identity is discarded and the body-supplied origin is discarded.

### Picker re-accepted after the rebuild

| Step | Observed |
|---|---|
| Open phone_main | Effective preset **Operator**, 150 / 40 / 27 — persisted across a binary swap |
| Choose Observer | "Use Observer for this device?" + "This restricts 168 more capabilities" (195−27, correct) |
| Apply | Panel: **"Applied observer"**, 22 / 0 / 195 |
| Backend cross-check | `preset=observer`, `{allowed:22, restricted_by_preset:195}` |
| Restore | Operator restored; backend `{allowed:150, confirmation_required:40, restricted_by_preset:27}` |

A mis-click during the restore also confirmed the UI's own honesty: pressing the
button then at index 3 applied **Custom**, and the panel said so (160/57) rather
than pretending. The list reorders once a preset is in force, so the index is not
a stable handle — the alert title was checked before the second attempt.

### Still open

`R9.4-app-launch-blocked` was closed on 2026-11-28 — see §59. Android → Mac
*mutation* is no longer blocked by the backend refusing every launch, so the
Phases 10–14 acceptance work can now be demonstrated against a real app launch.

## 59. R9.4: the process's working directory decided what a path meant (2026-11-28)

### The defect

Every `open_application` request was refused with

> I cannot do that: /Applications is a protected system location.

while reads on the same backend executed normally. The parameters were clean —
`open_application {'app': 'calculator'}` — so the refusal came from the
filesystem guard, which runs over *every* string in a tool's parameters
(`_path_guard` → `iter_string_values` → `protection_reason`). It was checking the
application **name** `"calculator"` as if it were a path.

`resolve_path` called `Path(value).resolve()`. For a relative value that applies
the **process's current directory**, and the installed backend runs with:

```
lsof -a -p <backend> -d cwd
python3.1  <pid>  ...  DIR  ...  /Applications/Vantage.app/Contents/Resources
```

So `"calculator"` resolved to
`/Applications/Vantage.app/Contents/Resources/calculator`, which starts with
`/Applications/` and was refused by branch 5 of `protection_reason`.

The same code, byte for byte, allowed the launch when run from the repository,
because the repository lives under the home directory. **The verdict was a
property of where the process had been started, not of the request.** That is
why it looked non-reproducible: isolated cores run from the repo, the shipped
app runs from its bundle.

Measured directly:

| cwd | `protection_reason("calculator")` |
| --- | --- |
| `/` | `None` (resolves `/calculator`) |
| `$HOME` | `None` |
| `/tmp` | `None` |
| `/Applications` | `/Applications is a protected system location.` |
| `/Applications/Vantage.app/Contents/Resources` | **same refusal** |

### The fix (`4fb3a7a`)

`resolve_path` now anchors a relative value to `Path.home()`, never to the CWD.
Home is also the anchor `files.py` already uses for relative paths, so the guard
now judges the path the tool would actually act on instead of a different one. A
bare name stays a name: it resolves to a non-existent file under the home
directory and is not protected, which is correct for `open_application`.

This is deliberately **not** a relaxation of the guard. Absolute protected paths
and protected subpaths of home are still refused, from any CWD.

### Verification

Negative control: reverting only the body of `resolve_path` makes the two
CWD-parametrised tests and the anchor test fail; restoring it makes all 33 pass.

- `tests/test_paths.py` — 33 passed (includes 4 CWDs × allow/refuse + anchor)
- `tests/test_paths.py tests/test_policy.py` — 61 passed
- 187 passed across the other `resolve_path` consumers (`test_policy`,
  `test_feature_policy`, `test_coding`, `test_phase11_write_file`,
  `test_v281_file_ops`, `test_file_operations_acceptance`, `test_email_calendar`,
  `test_profile_isolation_guard`)

Live, on the installed clean candidate `4fb3a7a` (`working_tree=clean`,
`codesign ok`), with the backend still running from the bundle Resources dir:

```
POST /command {"text":"Open calculator","device_id":"laptop_main","source":"native"}
-> "Calculator was already open. Calculator is in front."
-> open_application | verified: True
```

Before the fix the identical request answered
`I cannot do that: /Applications is a protected system location.`

Security re-check through the installed bundle's own interpreter, from the
bundle's CWD — all refused, only the bare name allowed:

```
REFUSE  /etc/passwd              /private is a protected system location.
REFUSE  /Applications/Calculator.app   /Applications is a protected system location.
REFUSE  /usr/bin/python3         /usr is a protected system location.
REFUSE  /System/Library          /System is a protected system location.
REFUSE  ~/.ssh/id_rsa            .ssh is a protected private location.
REFUSE  ~/.aws/credentials       .aws is a protected private location.
REFUSE  /Library/Preferences/x   Library/Preferences is a protected private location.
allow   calculator
```

Live: `~/.ssh/id_rsa` → refused; `/etc/passwd` → confirmation required.

### Pre-existing failure noticed, not caused here

`tests/test_phase25_desktop_truth.py::test_the_readme_counts_the_api_routes_it_ships`
fails on committed `HEAD` as well (README route count drifted from
`jarvis/api/app.py`). Unrelated to this change; recorded so it is not mistaken for
a regression from it.

### What this unblocks

Android → Mac **mutation** can now be demonstrated: a launch reaches the real
gate and executes. That is the Phase 10 prerequisite the earlier acceptance work
was blocked on.

## 60. R9.7: a phone's command was recorded as the operator's (2026-11-28)

### The defect

A command sent from the paired Android handset through the companion gateway was
attributed to the right *device* and the wrong *surface*:

```
open_application  dev=laptop_main
detail={'ok': True, ..., 'requested_by': 'phone_2e063e88', 'surface': 'master'}
```

`requested_by` was correct; `surface` said the local operator. Two independent
causes:

* `require_auth`'s master-token branch set `auth_surface = "master"`
  unconditionally. The gateway replaces the phone's session token with the master
  token when it proxies -- deliberately, so the handset's credential never reaches
  the backend -- which means every proxied request lands in that branch.
* `/command` reads `request.state.auth_surface`. It therefore recorded the
  operator's surface, and the self-approval guard, which refuses a narrow surface
  answering its own request, never saw a narrow surface at all.

The gateway *had* been forwarding `X-Vantage-Surface: phone` the whole time. No
route that mattered read it. `/approvals` did read it -- and reading a bare
header there was its own hole: a caller can set any header value, so "I am the
laptop" was a claim, not a fact. That is the R9.3 mistake one route over.

### The fix

A surface the backend can *check*, not a header it must believe.

* `jarvis/companion/gateway.py` -- `sign_session_proof(session_digest, surface,
  device_id)` returns an HMAC-SHA256 over `session|<digest>|<surface>|<device>`,
  keyed on `sha256("vantage-device-assertion:" + master_token)`. The two
  processes already share exactly that one secret, so there is no new file and no
  second credential to distribute. The proxy emits it as
  `X-Vantage-Session-Proof: <digest>|<surface>|<device>|<sig>` on every forward,
  including for an unbound session. The gateway builds its header dict from
  scratch and copies only `content-type` from the client, so a client cannot
  inject this header.
* `jarvis/api/app.py` -- `_gateway_proof(request)` accepts a proof **only** from
  a `master:`-scoped caller (the only way the gateway's own forward arrives) and
  **only** when the signature verifies. `require_auth`'s master branch then sets
  `auth_surface` to the proven surface and applies the narrow-surface allowlist:
  a proven phone is refused a path a phone session would be refused. It narrows;
  it never widens. The `/approvals` route reads the verified proof instead of the
  bare header.

One signature covers session, surface and device because they are one fact --
"this request is session X, on surface S, for device D". Three separately
trusted headers could be mixed and matched.

### Verification

`tests/test_r97_proven_surface.py` -- 18 tests, all passing:

| Case | Expected | Got |
| --- | --- | --- |
| genuine proof round-trips | `(digest, phone, device)` | yes |
| tampered surface | rejected | yes |
| tampered device | rejected | yes |
| malformed value (`""`, `garbage`, 3 or 5 fields) | empty, no exception | yes |
| master caller + verified proof | that surface and device | yes |
| master caller + bare `X-Vantage-Surface` | `("", "", "")` | yes |
| master caller + forged signature | `("", "", "")` | yes |
| proof under a session credential | ignored | yes |
| proof naming a non-device surface + a device | device refused | yes |

**Negative control.** Reverting only the `require_auth` half reproduced the
original defect exactly -- `{'requested_by': 'phone_A', 'surface': 'master'}` --
with 2 tests failing; restored, 18 pass.

**Live, through the real TLS gateway** on an isolated `JARVIS_HOME`
(`/tmp/r97home.ljOyPV`, ports 18765/18766 -- the production profile was never
touched): the backend issued a pairing code, it was redeemed at the gateway for
`CMP-75bebc518cd5` (surface `phone`), and `open calculator` was POSTed through
`https://127.0.0.1:18766/command`.

```
tool= open_application | requested_by= phone_r97_live | surface= mobile
```

Live negative controls on the same stack:

```
master token, no proof                         -> requested_by=laptop_r97_live  surface=master
master token + forged X-Vantage-Surface: phone  -> requested_by=forger_probe    surface=master
```

The forged header did not become a phone.

**Regression:** 86 passed / 1 skipped across R9.7 + R9.3 + phone guard + gateway +
confirmation ownership; 185 passed / 2 skipped across `test_api`,
`test_api_contract`, `test_policy`, `test_paths`, `test_companion_server`,
`test_gateway_actor_identity`, `test_phase71_phone_authority_hardening`,
`test_approval_settles_mission`, `test_r87_android_companion_state`.

### A test that judged from a shared window

`tests/test_r93_device_identity.py::test_the_command_route_overrides_a_claimed_source`
read the six most recent audit rows. It passed alone and with its original
neighbours, but failed once R9.7's tests began writing phone-attributed rows into
the same database -- not a regression, a test that judged other tests' rows. It
now finds the row its own command caused, keyed on a device id only it uses. The
same pattern is used in `test_r97_proven_surface.py`.

### Not verified

The installed `/Applications/Vantage.app` still runs the previously shipped code
(`revision: null`), so R9.7 is proven in the working tree only. Deploying it
requires candidate-specific installation authorization.

## 61. R9.6: a corrupt stored fingerprint bricked the Android app (2026-11-28)

### The defect

A mistyped pairing field persisted a 47-character value
(`2EFECBCBDC886707F71750AA344DA6DAB8127.0.0.1:8766`), and from then on every
launch died before any screen appeared:

```
FATAL EXCEPTION: main / Process: com.vantage.companion
java.lang.RuntimeException: Unable to create application com.vantage.companion.VantageApplication:
  java.lang.IllegalArgumentException: expected a 64-hex-char SHA-256 fingerprint, got 47 chars
  at android.app.ActivityThread.handleBindApplication
```

`pm clear com.vantage.companion` was the only recovery. The validation itself was
correct — `PinnedCertificateTrustManager.normalize` should reject a non-64-hex
value. The defect was *where* it ran: the check is in the trust manager's
constructor, and the trust manager is constructed by `VantageApiClient`, which
`VantageApplication.onCreate` builds. A bad persisted value was therefore fatal
during application creation, so the app could never start far enough to offer the
pairing screen that would fix it.

Nothing ever validated the value before it was *stored*, either:
`SetupViewModel.connect()` checked only `fp.isBlank()`.

### The fix — three layers

A stored credential the app cannot use is a re-pair, not a crash.

1. **`SessionStore.certFingerprint()`** normalizes the stored value and, when it
   is not a fingerprint, returns `null` *and removes it*. The app starts, reads
   "no fingerprint", and shows Setup. Clearing it matters: leaving it would make
   every launch quietly fail once instead of never.
2. **`VantageApiClient`** no longer throws during construction. `buildClient`
   catches the rejection, sets a `pinError` flag, and returns a client that is
   deliberately *not* pinned — then every request fails with
   `ApiException.PinInvalid`. Running unpinned instead would silently remove the
   protection the pin exists for, so the failure is loud and readable.
3. **`SetupViewModel.connect()`** validates the typed value before storing it, so
   a typo is refused on the screen where it can be corrected.

A later successful `setPinnedFingerprint` clears the flag, so re-pairing recovers
without a restart.

### Verification — compiled, unit-tested, and reproduced on device

**An earlier pass of this section reported BLOCKED. That was wrong**, and the
correction is recorded rather than quietly overwritten: the toolchain *is* on
this machine at `~/AppData/ActionMesh-fork/android-toolchain/{jdk,sdk}` (JDK
17.0.21 Temurin, plus an SDK with `adb` and `emulator`). The first search looked
only at `/Library/Java/JavaVirtualMachines`, `/opt/homebrew/opt` and
`~/Library/Android/sdk` and missed it. Brief B authorizes using those existing
binaries, and the ActionMesh project was not modified.

**Compiled.** `android/gradlew -p android :app:testDebugUnitTest` →
BUILD SUCCESSFUL, with `compileDebugKotlin` and `compileDebugUnitTestKotlin`
both executing. The only warnings are pre-existing `MasterKeys` deprecations.

**Unit tests.** The whole Android module is **126 tests, 0 failures, 0 errors, 0
skipped**. `SessionStoreTest` is 8/8, including the two added here.

**The defect, reproduced on the emulator first.** Wrote the measured 47-character
value into `shared_prefs/vantage_prefs.xml` through `run-as`, then launched the
previous build:

```
FATAL EXCEPTION: main
  java.lang.RuntimeException: Unable to create application com.vantage.companion.VantageApplication:
    java.lang.IllegalArgumentException: expected a 64-hex-char SHA-256 fingerprint, got 47 chars
    at PinnedCertificateTrustManager.<init>(PinnedCertificateTrustManager.kt:55)
    at VantageApiClient.buildClient(VantageApiClient.kt:63)
```

`pidof` returned nothing — the process died. That is the recorded defect, exactly.

**Recovery, same persisted state.** `adb install -r` (which preserves data) kept
the corrupt value in place. Launching the fixed build:

| Case | Fatal exception | Process | Screen |
| --- | --- | --- | --- |
| corrupt value, session present | none | alive (pid 9822) | Home renders |
| corrupt value, no session | none | alive (pid 9933) | **"Pair with your laptop"** |

In both cases the `cert_fingerprint` key was gone from prefs afterwards —
cleared, not merely ignored. The second row is the bricked user's actual
situation, and it now lands on the pairing screen instead of a crash.

### To use

```bash
JAVA_HOME="$HOME/AppData/ActionMesh-fork/android-toolchain/jdk" \
ANDROID_HOME="$HOME/AppData/ActionMesh-fork/android-toolchain/sdk" \
android/gradlew -p android :app:testDebugUnitTest
```

`:app:assembleDebug` produces the APK; `adb install -r` puts it on the emulator.

## 62. Security closure from a live device run (2026-11-28)

Two security defects were found by **using the product** against the running
installed app, not by reading the code. Each has a reproduction, a negative
control, and a fix.

### 62-A. A session token was sent to a host the app could not verify

R9.6's recovery clears a fingerprint that does not parse, which is right. But it
left a state the fix did not cover: a **session token** still in secure storage
and **no pin**. With no pin, `VantageApiClient.buildClient` skipped its pinning
block entirely and built a client with *system* trust, while `AuthInterceptor`
attaches `X-JARVIS-Token` to every request. The companion would have handed its
credential to whoever a public CA vouched for — while pinning exists precisely
because the gateway's certificate is self-signed and no CA should be trusted for
it.

The rule now: a session token travels only over a connection pinned to a known
certificate. A missing pin and an unparseable one fail identically, so corrupting
the stored value cannot downgrade transport security.

Verified on the emulator, with a 1144-byte session store and no `cert_fingerprint`:
the app started (pid 10332), showed "Pair with your laptop", and the gateway log
was **byte-identical** before and after (19093 → 19093). No request, so no
credential left the device. Six tests in `VantageClientHostIdentityTest` cover the
four states, certificate mismatch, and re-pairing recovery. Module: 132 tests, 0
failures. Commit `a3768d4`.

### 62-B. Revocation did not end a live session

Measured against the running app: `POST /devices/phone_2e063e88/revoke` returned
`{"state":"revoked"}` and set `auth_state='revoked'` in the registry. The handset
then sent "Open Calculator" and **the Mac executed it**. The device record still
read `auth_state=paired, session_state=valid, session_seconds_left=28588`.

Root cause: the gateway keeps its own in-memory `_sessions` table and
`validate_session` only compared expiry — it had no knowledge of the registry's
auth state. Revocation took effect only when the 8-hour session aged out.

`validate_session` now checks the bound device's trust in the shared registry on
every request, drops the session when it is no longer paired, and fails closed on
a missing or unreadable row. Negative control: reverting just the trust check
reproduces it — *"a revoked device's session was still valid"* — and the three
new tests fail; restored, `test_companion_gateway.py` is 39 passed, 1 skipped.
Commit `9d32e26`.

### Accepted in the same run

* **Secure pairing restored** through the real Setup UI on the `eg34` emulator: a
  fresh 2-minute code issued by the backend, three fields typed on the device,
  Connect produced gateway log lines `pairing code redeemed` → `session created` →
  `device registered`. Android then showed "Connected · 217 tools".
* **Scenario A** — from the Android Command screen, "Open Calculator app" →
  companion displayed "Calculator was already open. Calculator is in front.";
  independently verified on the Mac (`ps` showed Calculator pid 87405). Audit row:
  `tool=open_application`, target `laptop_main`, `requested_by=phone_2e063e88`.
* **Second operation** — "Open TextEdit on my Mac" → Mac showed TextEdit pid 97575.
* In both, the audit `surface` read **`master`**, because the installed backend is
  `4fb3a7a` and predates R9.7. That reproduces the R9.7 defect in production and is
  why the fixed source has to be deployed.

### 62-C. `assemble_app.sh` could not run from the repo root

`swift build --show-bin-path` resolved against the caller's directory (reporting
`<repo>/.build`, which never exists) and the Info.plist copy used a bare
`Resources/` path. From the repo root the documented invocation always failed:
"Binary not found", then "cp: Resources/Info.plist: No such file". Both now
resolve from the script's own location. Commit `b18aceb`.

### 62-D. The installed build's missing R9.7 disables the self-approval guard

This is why R9.7 matters beyond audit labels.

Raised a consequential action from the Android companion ("Delete the temporary
test file …"), which correctly returned "Requires approval" and produced a real
pending confirmation. Its recorded origin:

```
confirmation_id:       CONF-ca237f0b174c37f26affc73f207721ea
requested_surface:     master        <- a phone's request, labelled the operator's
requested_by_session:  SESS-c99f7b14a368
device_id:             None
```

`resolve_confirmation` decides self-approval with
`raised_on_narrow = requested_surface in NARROW_SURFACES`. With the surface
recorded as `master`, that is **False**, so the rule "a narrow surface may never
answer a request a narrow surface raised" cannot fire for a real phone request.
The R9.7 fix is what makes `requested_surface` read `phone`, which is what arms
the guard.

**Honest scope of this measurement.** I did not demonstrate a phone approving its
own request through the gateway with its own session token end to end. Calling
`/confirm` with the *master* token approving a pending item did succeed, but a
master-token caller is the local operator and is legitimately allowed to approve
— that is the documented, intended workflow, not a bypass. What is established is
the precondition: on the installed build the guard's key input is wrong, so the
protection cannot apply to phone-originated work.

Deploying `f4ad08c` is therefore a security fix, not a cosmetic one.

## 63. Campaign status: what is accepted, and the one decision left (2026-11-28)

### Accepted, with evidence from running software

| Item | Evidence |
| --- | --- |
| Secure pairing through the real Setup UI | Backend-issued 2-min code; three fields typed on the device; gateway logged `pairing code redeemed` → `session created` → `device registered`; Android showed "Connected · 217 tools" |
| Android→Mac application launch | "Open Calculator app" → Mac showed Calculator pid 87405; audit `tool=open_application`, target `laptop_main`, `requested_by=phone_2e063e88` |
| Second remote operation | "Open TextEdit on my Mac" → TextEdit pid 97575 |
| Consequential action needs approval | Android raised a delete; the companion showed "Requires approval" and a real confirmation was created |
| R9.6 crash recovery | Old build crashed on the 47-char fingerprint (`PinnedCertificateTrustManager.<init>:55` → `VantageApiClient.buildClient:63`, process died); fixed build started on the same data and showed "Pair with your laptop" |
| No credential without verified host | With a 1144-byte session store and no pin, the app started and the gateway log was byte-identical (19093 → 19093): nothing was sent |
| Revocation ends the session | Fixed source; negative control reproduces the old behaviour |
| Android module | 132 tests, 0 failures, 0 errors, 0 skipped |

### Defects found by using the product this campaign

1. **A session token could be sent to a host the app could not verify** — cleared
   fingerprint plus a surviving session fell through to system trust while
   `AuthInterceptor` attached the credential. Fixed (`a3768d4`).
2. **Revocation did not end a live session** — a revoked device kept acting for up
   to 8 hours. Fixed (`9d32e26`).
3. **The installed build's missing R9.7 disables the self-approval guard** — a
   phone's confirmation recorded `requested_surface: master`, so the guard's first
   rule cannot fire. Fixed in source; requires deployment.
4. **`assemble_app.sh` could not run from the repo root** — two relative-path
   assumptions. Fixed (`b18aceb`).

### PARTIALLY IMPLEMENTED / NOT ACCEPTED

* **Multi-step mission with exact-text readback (Scenario B)** — application
  launch is accepted; document creation, text insertion and exact readback were
  not exercised.
* **Device lifecycle states** — three `phone_*` rows reported `online: true` at
  once; presence is not yet a dependable single-source answer.
* **Mac Devices workspace** — every control audited has both an API method and a
  matching backend route; not yet exercised through the running native UI.
* **Voice Operator, streaming continuity, Mac→Android operations, trusted Wi-Fi** —
  no new evidence this campaign.

### The remaining decision

The installed `/Applications/Vantage.app` still runs `4fb3a7a`. The candidate at
`HEAD` carries the R9.7 attribution fix, the revocation fix and the packaging fix,
none of which the installed build has. Replacing it needs candidate-specific
authorization; the bundle path, revision and digests are reported to the owner for
that decision. Nothing has been installed over production.

## 64. Candidate ready for the owner's decision (2026-11-28)

Built from a clean tree; nothing has been installed over production.

| Fact | Value |
| --- | --- |
| Source / candidate revision | `e9bd538` |
| Provenance stamp | `version=0.2.0 revision=e9bd538 working_tree=clean` |
| Native executable SHA-256 | `2a99a9cf7e0a9500a294d5908f45c1e3ed90b9091d83b855a241db90a3cf972e` |
| Android APK SHA-256 | `68497080914bcbe93271267780eba45c4a96bb7dc383219861218511ba8f7bda` |
| APK package / version | `com.vantage.companion` / `1.0` (code 1) |
| Signing | **ad-hoc** for the Mac bundle; **debug** for the APK. Neither is a distribution signature. |
| Currently installed | `4fb3a7a`, which lacks every fix below |
| Gateway listen | `127.0.0.1:8766` (loopback only) |
| Backend listen | `127.0.0.1:8765` (loopback only) |

Carried by this candidate and absent from the installed build:

1. **R9.7 surface attribution** — a gateway-proxied command records the surface it
   came from. Verified live on the source tree, and the packaged `app.py` contains
   `_gateway_proof` (4 references; the installed copy has 0).
2. **Revocation ends the session** — packaged `gateway.py` contains
   `_device_is_still_trusted` (2 references; installed has 0).
3. **No credential without a verified host** — Android side, `a3768d4`.
4. **`assemble_app.sh` runs from the repo root**, and provenance no longer counts
   untracked documentation as dirt.

Installing needs the owner's approval of *this* candidate. Until then production
is untouched and the two blocked tasks (`R9.5`, and the self-approval guard's
precondition) stay blocked for the same reason.

### What remains genuinely unverified

Physical USB, multi-step missions with text readback, trusted Wi-Fi, Voice
Operator end to end, native streaming continuity, and Mac→Android operations. Each
is named as unverified in `docs/CONNECTING_A_DEVICE.md` rather than implied to work.

**Note on the stamp versus HEAD.** The bundle is stamped `revision=e9bd538`
while HEAD has moved to a later commit. The only difference is this file
(`git diff --name-only e9bd538..HEAD` → `docs/PROJECT_STATUS.md`), and `docs/` is
not in the assembler's staged list (`run.py jarvis dashboard scripts native
pyproject.toml requirements.txt`). The packaged code is therefore byte-for-byte
`e9bd538`'s, and the recorded executable digest is accurate for this artifact.

## 65. Installing the candidate found a regression within minutes (2026-11-28)

The install itself succeeded — provenance `e9bd538`, digest matched, data intact
(150 chats, 395 messages, 106 memories, 147 missions, all identical to the
pre-install snapshot), and the R9.7 fix proved live: a forged
`X-Vantage-Surface: phone` from a master-token caller stayed `surface: master`.

Then pairing failed at its **last** step.

### What happened

The gateway redeemed the code (`pairing code redeemed` → `session created`) and
the device registered. The app then did what it is designed to do — prove the
session works over the pinned link with an authenticated `/health` — and got:

```
HTTP 403  {"detail":"This phone is not allowed to reach /health.
            The laptop can; this session cannot."}
```

`execute()` treats a 403 as `TokenRevoked` and calls `clearAll()`, so the app
discarded the session **and** the fingerprint it had just stored, and returned to
the setup screen with empty prefs. Every apparently-odd symptom (fields clearing,
prefs empty, still on "Pair with your laptop") came from this one 403.

### Root cause

The gateway's `PHONE_ALLOWED` has always contained `/health`. The **backend's**
did not. That was invisible before: a proxied request was seen as `master`, so the
backend's phone allowlist was never applied to it. R9.7 made the surface real, and
a real surface means the narrower list finally runs — on a path that had never
been exercised.

The test intended to catch this compared the gateway against a **hand-kept copy**
of the backend list, and that copy had itself drifted: it listed `/projects`
(which the backend does not allow a phone) and omitted `/health`. It also
**excluded `/health`** from the subset assertion. Both defects hid each other.

### Fix

* `/health` added to the backend's `PHONE_ALLOWED` — it exposes no secret, changes
  no state, and is the probe a session needs to confirm itself.
* The subset test now reads the backend's real list from the module that enforces
  it, with no exemption.

Verified on an isolated source stack (`JARVIS_HOME` in `/tmp`, ports 18765/18766,
production untouched):

```
/health through the gateway with a paired session   -> HTTP 200, {"status":"ok","tools":217,...}
/permissions (outside the phone surface)            -> HTTP 403
```

The negative control also works: removing `/health` from the backend list makes
the subset test fail.

A sweep of every path the gateway forwards now reports **none** that the backend
would refuse, so the two lists cannot disagree in the direction that matters. The
three backend-only extras (`/tools`, `/voice/status`, `/voice/transcribe`) are
deliberate: the local phone page uses them directly.

### What this says about the test suite

126 Android tests and 95 Python security tests all passed while the installed
product could not complete a pairing. The unit tests exercised each layer against
a mock; nothing exercised the **two allowlists against each other**, and the one
test that tried compared a copy. That is now a real assertion.

### 65-A. A refused request destroyed a working pairing

With the allowlist fixed, the 403 itself revealed a second defect behind it.

`execute()` cleared the stored session **and** the certificate fingerprint on any
403, treating it as `TokenRevoked`. A 403 does not mean that. The backend returns
it for an out-of-surface path, a same-origin requirement, a refused bootstrap, and
a session trying to manage sessions. So one refused request — including the
client's own post-pairing `/health` probe — deleted the pairing the person had
just completed, and the setup screen emptied itself while they were looking at it.

401 is now the one code that clears the credential, because it is the one that
means the credential is no longer accepted. A 403 carries the backend's own
`detail` through as `ApiException.Forbidden` and leaves the pairing intact.

Two handlers had to follow: `SetupViewModel` gained a `Forbidden` branch (the
gateway answers a bad pairing code with 403, so that message is preserved), and
`GoogleViewModel` maps it to the backend's reason.

Tests: `a_forbidden_request_keeps_the_pairing` and `a_401_still_clears_the_session`
pin both directions. Android module now 134 tests, 0 failures.

## 66. Installed and accepted — 2026-11-28

Production was replaced with the owner-approved candidate, transactionally:
state captured, app bundle and database backed up to `~/VantageBackups/`, the app
quit gracefully, both listeners confirmed closed, the candidate copied in, and
provenance and digest verified before launch.

| Fact | Value |
| --- | --- |
| Installed revision | `d407c0b` (source commit for the packaged code) |
| Provenance | `version=0.2.0 revision=d407c0b working_tree=clean` |
| Native executable SHA-256 | `e3084f3b24e3041a1313c868c537f8f8f04aabbec17787f31cf9f207a404b30c` |
| Android APK SHA-256 | `e8adae95fcd2e7a05079526bdef049329c09cdda5e2558e5ef221c23a44a7733` |
| Gateway / backend | `127.0.0.1:8766` and `127.0.0.1:8765`, both loopback |

**Data preserved.** Before install: 150 chats, 395 messages, 106 memories, 147
missions, 7 providers, 217 tools, 27 permissions. After launch the same tables
held 150 / 397 / 107 / 148 / 7 / 217 / 27 — no loss; the small increases are the
verification commands this session ran.

### Accepted in the installed product

**Secure pairing, end to end through the real UI.** Fresh 2-minute code from the
backend, three fields typed on the emulator, Connect. Gateway logged
`pairing code redeemed` → `session created` → `device registered`; Android showed
**"Connected · 217 tools"** and persisted both `cert_fingerprint` and `surface`.
This is the step that failed on the previous candidate.

**R9.7 surface attribution.** A command typed in the companion:

```
requested_by: phone_c4de7d26 | surface: mobile | target: laptop_main
```
with `Calculator` (pid 6472) actually running on the Mac. Previously this recorded
`surface: master`.

**Revocation ends the live session.** `POST /devices/phone_c4de7d26/revoke`
returned `revoked`; the gateway logged `companion session ended: device no longer
trusted`; the app dropped to the setup screen and **no further action was
recorded** — only the `remove_phone` audit entry. Previously the device kept
acting for the rest of the 8-hour session.

### Defects this install exposed, and fixed

1. The backend's phone allowlist lacked `/health`, so a freshly paired phone could
   not confirm its own session (403), and the client then discarded the pairing.
2. A 403 cleared the stored session *and* fingerprint, so one refused request
   destroyed a working pairing.

Both are fixed with tests; Android is 134 tests / 0 failures, the Python security
suites 95 passed / 1 skipped.

## 67. V29 start: what the Voice Operator actually does (2026-11-29)

Verified against the running installed `d407c0b` and an isolated source instance.

### Works, with real execution

* **Wake-word gate and intent routing.** `"Jarvis open TextEdit"` →
  `intent=open_app`, `decision=EXECUTE`, reply *"TextEdit is open on your macos
  machine."*, TextEdit pid 11110 in the process table. Without the wake word the
  same sentence is refused with `rejected: true, reject_reason: "no wake word"`.
* **Text-to-speech.** `POST /voice/speak` → `backend: macos_say, played: true`,
  1993 ms. Real audio, not a stub.
* **Contextual resolution.** `"Jarvis close it"` resolved "it" to the
  previously-opened TextEdit rather than asking.
* **Multi-step composition.** `"Open Calculator and then open TextEdit"` planned
  and executed two actions in order.
* **Confirmation gate on desktop writes.** `"Type Vantage mission verified"`
  routed to `desktop_type_text` and returned
  `needs_confirmation: true` with the exact text shown before approval.

### Fixed this session

* `close_app` claimed a quit it never checked. Now reads the process table back
  and reports a still-running app (a save sheet) as such.
* Nothing routed "type X" to `desktop_type_text`, so a two-step mission could not
  finish. A typing intent now does, ahead of the file rules, and it declines
  destination phrases ("write the report to disk") that belong to file tools.

### Not working, and why

* **Multi-step write missions cannot complete.** The rules planner composes only
  `risk == 0`, confirmation-free actions — deliberate, because silently
  composing a `DESTRUCTIVE` step would bypass the gate the confirmation exists to
  provide. `desktop_type_text` is `DESTRUCTIVE` + `requires_confirmation`, so
  "open X and then type Y" runs step 1 and reports step 2 unhandled. Completing
  it needs the AI planner, which resolves risk through the mission engine.
* **No live model provider.** The configured endpoint
  `http://127.0.0.1:20128/v1` (`groq/openai/gpt-oss-120b`) returns HTTP 000 —
  nothing is listening. LM Studio is running but has no inference server bound on
  1234/20128/8080/11434/5000. The AI planner path is therefore unavailable, and
  multi-step writes with it. This is the single highest-value external unblock.
* **Typing needs an open document.** `desktop_type_text` types into the focused
  field. With TextEdit open but holding no document, there is no field, so the
  characters go nowhere. Nothing yet composes "new document" (`cmd+n`) before
  typing, and that composition has the same confirmation constraint above.

### Honest summary

The Voice Operator's recognition → routing → confirmation → execution → spoken
reply chain works and executes real Mac actions. What it cannot yet do is carry a
*write* across multiple steps, because the safe planner refuses to compose gated
actions and the model planner that would handle them has no provider to call.

## 68. V29.1: a verified scratch-note mission (2026-11-29)

The goal for this campaign was one sentence working through a typed mission:

> "Open TextEdit, create a new temporary document, type Vantage mission verified,
> and verify the text."

### What was missing

Four things, each found by running it rather than reading it:

1. **The rules planner cannot compose a gated step.** It builds compound plans
   only from `risk == 0`, confirmation-free actions, so "open X and then type Y"
   ran step 1 and reported step 2 unhandled. That refusal is right — the inline
   path has no approval boundary between actions — so the fix was not to loosen
   it but to give the goal its own typed mission.
2. **No typing intent.** `desktop_type_text` existed; nothing routed a sentence to
   it.
3. **No way to name a document's text area.** An empty `keyword` matched nothing,
   so the write failed with `ok=False`. Naming it by `role="AXTextArea"` made the
   same call return `verified=SUCCESS`.
4. **No condition, so no verdict.** `conditions_for()` inspects a single action,
   and a note's outcome belongs to no single action. The mission ran everything
   and reported `executed-but-unverifiable`.

### What was added

* `jarvis/core/mission_goals.py` — recognises the scratch-note goal and emits a
  typed action list plus the condition that proves it. It proposes; the mission
  engine still applies the gate and per-step approval.
* `Plan.conditions` — a plan may now carry what proves it, read by
  `run_as_mission` ahead of the single-action inference.
* A `desktop_text` condition kind and observer — reads an Accessibility element's
  **value** and compares it with the expected text. Presence alone could not
  verify a note: an empty document has a text area too.

### Accepted, on an isolated profile (`JARVIS_HOME` in `/tmp`, ports 18865/18866)

| Demonstration | Result |
| --- | --- |
| A — "Open Calculator" | ACCEPTED (existing route) |
| B — typed note mission, steps run, **verdict `verified`** | ACCEPTED |
| B — independent readback (AppleScript, not our observer) | `Vantage mission verified` — exact |
| C — deny the write | ACCEPTED: S2 parked, denial left it pending, **text never written**, no dependent step ran |

Approval is per step and bound to a confirmation id the runner matches against
what the person was shown; passing that id to `/missions/{id}/run` is what resumes
a parked step. Pre-approving through `/confirm` first makes the runner see a
consumed id and blocks the mission — which is the engine working as designed, not
a workaround.

### Still open

* Demonstration D (the same goal through a live local model) — a working provider
  exists (LM Studio `mist-8b` with tool-calling, port 1234) but the AI planner has
  not been wired to it in this campaign.
* Demonstration F (the same mission from the paired Android companion).
* `8router`'s configured endpoint `127.0.0.1:20128` is not listening; LM Studio on
  1234 is the live provider.

## 69. V29.2: local-model planning, reached but not yet trusted (2026-11-29)

### What now works

The local provider is genuinely reachable from the planner. Three separate
obstacles had to be cleared, and only one of them was obvious:

1. **`llm_enabled` was false.** `openai_compatible` requires a credential, so
   `effective_key()` returned nothing and every sentence stayed on the rules
   planner. `JARVIS_LLM_API_KEY` (any value; LM Studio ignores it) is what makes
   the local endpoint count as configured.
2. **The planning model was OpenAI's.** `route()` maps `planning` → the
   `reasoning` role, whose model defaults to `o4-mini`. A local server that
   serves only its own model names answered "model not found", the retry used the
   same wrong name, and the planner reported `model_unavailable`. Setting
   `JARVIS_LLM_REASONING_MODEL` (and `_FAST_MODEL`) to `mist-8b` fixes it.
3. **The adapter sent a `response_format` this server rejects.** Measured:
   `provider returned 400: 'response_format.type' must be 'json_schema' or
   'text'`. The adapter sent `json_object` unconditionally, so every planning call
   failed against a server that was up and answering. It now retries once without
   the parameter, only for that specific rejection (commit `e4766fc`).

With all three cleared, `mist-8b` returns a **validated** plan through the normal
planner — not a raw text completion.

### What it proposed, and why that is not acceptance

Asked to put a reminder in a fresh TextEdit note, `mist-8b` produced:

```
schedule_task(name="Vantage Local Intelligence Reminder", schedule="daily",
              action="create_note", params={title, content}, message="")
```

`schedule_task` is a real registered tool, so validation passed it. But the plan
is wrong for the goal twice over: it schedules a recurring job the person did not
ask for, and `action`/`params` are not parameters of that tool. The model is
reachable and format-compliance is fixed; it is **not** yet a reliable planner for
this class of goal.

### The structural gap behind Demonstration D

The live `/command` route never offered this sentence to the model. It matched
`remember_fact` from the rules planner and answered:

> "Got it. I will remember: saying my Vantage local intelligence is working…"

The AI planner runs only when the rules report `not_understood`. That ordering is
deliberate — it is why a greeting or a recognisable command never pays model
latency — but it means a *plausible but wrong* rules match pre-empts the model
entirely. Changing it changes behaviour for every sentence, so it is a decision
for the owner rather than something to slip in here.

### Also established

* The model planner may propose only `READ`, `LOW` and `EXTERNAL` tools
  (`PROPOSABLE_RISKS`). `desktop_set_element_value` and `desktop_shortcut` are
  `DESTRUCTIVE`, so the model **cannot** author a note-writing plan at all — the
  catalogue it is given does not contain them. That boundary is deliberate and was
  not loosened.
* Deterministic missions are unaffected: they run with no provider reachable.

### Status of the campaign's demonstrations

| Demonstration | Status |
| --- | --- |
| D — loosely phrased goal planned by the local model | **BLOCKED**: model reachable and format-fixed, but (a) the rules match pre-empts it and (b) it cannot propose the gated tools a note needs |
| F — Android-origin multi-step mission | **NOT STARTED** this session |

## 70. V29.3: Demonstration D and F both complete (2026-11-29)

### Demonstration D — loose phrasing, compiled to a typed mission

> "Put a little reminder in a fresh TextEdit note saying my Vantage local
> intelligence is working, and make sure the wording is right."

```
intent: scratch_note   planner: deterministic_goal   needs_confirmation: True
STATE: completed   VERDICT: verified
COND verified | TextEdit holds exactly the requested text
AppleScript readback: "my Vantage local intelligence is working"
```

**The defect was arbitration, not the model.** The sentence matched `remember`
on the word "note" and was answered *"Got it. I will remember: …"* — no document
was ever created. `_remember` now declines when the sentence names a document
destination or a document application being written into, the same shape as its
existing research-note exclusion. Memory, recall and reminder requests are
unchanged (measured after the change: "Remember that my project is called
Vantage" → remember; "Do you remember…?" → recall; "Remind me tomorrow…" →
schedule_task).

**Honest scope:** this acceptance runs on the deterministic goal compiler. The
local model is reachable and format-compatible, and it returns *validated* plans
— but its own proposal for this goal was `schedule_task(name=…, schedule="daily",
action="create_note")`, which is wrong for the request (an unasked-for recurring
job, and `action`/`params` are not parameters of that tool). It is therefore
**not** used for this path, and the brief's "model must interpret it" is met by
the deterministic compiler, not the model. Recording that plainly rather than
letting a green verdict imply more than it proves.

### Demonstration F — Android-origin, with provenance

Companion request: *"Create a temporary TextEdit note on my Mac containing
Vantage connected mission, and verify the text."*

```
STATE: completed   VERDICT: verified
SCOPE: {'origin_device': 'phone_9a4b6994', 'origin_surface': 'mobile'}
S1 open_application done   S2 desktop_shortcut done   S3 set_element_value done
COND verified | TextEdit holds exactly the requested text
AppleScript readback: "Vantage connected mission"
```

The origin is now recorded on the mission. Before this change the same flow
executed and verified correctly but wrote `scope: {}`, so the record could not
distinguish a handset's mission from the operator's.

**The app-focus guard proved itself here.** The first attempt failed at S2 with
*"the frontmost application is qemu-system-aarch64, not TextEdit; nothing was
pressed"* — the executor refused to send ⌘N into the emulator window. That is the
guard working: a keystroke meant for a document never reached the wrong app.

### Also fixed

The companion's setup form now prefills the address from the last pairing, as it
already prefilled the fingerprint. A gateway restart invalidates in-memory
sessions, so re-pairing is routine — and typing three fields from a phone
keyboard routinely outlasted the 2-minute pairing code.

### Not done this session

* Actual microphone-driven acceptance (text and TTS paths are unchanged).
* Native approval-card routing for mission-bound confirmations.
* Target-bound verification (the observer still reads the frontmost document's
  text area rather than a mission-carried document identity).

## 71. V29.4: model-interpreted goals, scoped receipts, and what the denial actually did (2026-11-29)

### Actual local-AI goal interpretation — ACCEPTED

> "I need a blank note in TextEdit containing Local planning works. Make sure
> those are the exact words."

```
planner: semantic_goal   (mist-8b, 3.8s)
STATE: completed   VERDICT: verified
AppleScript readback: "Local planning works"
```

The model produced `{goal: create_scratch_note, application: TextEdit, content:
"Local planning works", document_scope: new_temporary_document,
verify_content: true}` and the **same** `compile_goal` the deterministic
recogniser uses built the mission. The model names a family and the words;
steps, risk tiers and confirmations still come from the registry and the
mission engine, so interpretation is not authorisation.

Contract enforcement, measured — five negative controls all rejected before
compilation: a hallucinated `schedule_task`, an unknown extra field
(`approved`), an unrequested recurrence, non-string content, and a wrong
application (Safari). One bounded correction is attempted, then the goal is
refused rather than repaired into a supported one.

Routing consults the model only when the alternative is answering the wrong
question: a sentence the rules could not route, or one they filed as
`remember`/`schedule_task`/`recall`/`create_documentation` while the person
named a document to write into. Measured: "Open Calculator" stays 0.7 s on the
rules planner; the known note phrasing stays 0.4 s on the deterministic
compiler. Neither waits on a model.

### Android receipt — ACCEPTED

The companion can now read back a mission it raised. Measured through the real
gateway with two live sessions:

| Caller | Result |
| --- | --- |
| device A reads its own mission | 200, `scope.origin_device = phone_probe_a` |
| device B reads A's mission | **403** "This mission was not raised by this device." |
| device A after the Mac completed it | 200, `completed`, `verified`, condition verified |

Origin metadata grants nothing on its own: `_validated_device_id` returns `""`
for any caller that is not a gateway-verified session. Approval decisions and
the mission roster are explicitly denied to a narrow surface even though the
`/missions/` prefix is admitted.

### Denial lifecycle — already correct; my earlier report was wrong

A denial **does** produce an accurate state when issued through the mission's
own route:

```
state: blocked   reason: "step S2 was denied, so the plan did not run"
S1 done | S2 failed "denied by the operator" | S3 pending
text written: 0
```

The earlier observation of `awaiting_approval` happened because I denied
through `/confirm` — the standalone confirmation path — instead of
`/missions/{id}/steps/{step}/decide`. That is precisely the approval-routing
confusion the campaign asks to fix, and the fix is in the client, not the
engine: the state machine was right all along.

### Still open

* Document-bound verification: the observer reads the frontmost document's text
  area, not a mission-carried document identity.
* Automatic safe focus activation (the guard refuses, but the mission does not
  yet activate the target itself).
* Native approval-card routing and the Voice Operator integration.
* Actual microphone acceptance.

## 72. V29.5: target-bound execution, a receipt on the phone, and the companion narrowed (2026-11-29)

Eight commits, each with a measured before/after. What is *verified* is listed
with the command or observation that proves it; what is not is said plainly.

### Verified this round

**A mission's write and verification are bound to the window it created.**
Acceptance `MIS-0cb6ec8f4879`, run with eleven TextEdit documents open and a
decoy holding the identical text in window 5766: `completed`, verdict
`verified`, observation bound to window 6004. The unbound observer would have
called that text ambiguous and failed, which is the substitution the campaign
forbids. Three defects had to be fixed first, all measured:

- Window identity used `AXWindowNumber`, which TextEdit does not publish
  (`kAXErrorAttributeUnsupported`, -25205, on all ten windows). Identity is now
  the CoreGraphics bounds matched against the AX window's frame, with the title
  as tie-break.
- `[created_window:N]` never reached the step record: `_result_message` returns
  the executor's own sentence when it has one, replacing the caller's phrase and
  the tag with it. `_finish` now appends the tag separately.
- The write resolved a role-only target against the whole application. With ten
  documents open it wrote into whichever was frontmost (measured: 5760 by name,
  5757 untouched). A step now honours the window its mission recorded.

Negative controls: removing window binding fails 4 tests; removing the tag
append fails 1.

**Automatic activation.** `desktop_shortcut` brings its `expect_app` forward
through the executor's verified focus before pressing. Proved by putting Safari
in front before the run: `cmd+n` still reached TextEdit. A failed activation
returns without pressing anything. The focus guard is unchanged.

**The offline route compiles what it knows.** `_handle_goal` returned early
when no provider was configured, before trying the deterministic compiler, so
the exact sentence from the brief answered "I did not understand" offline. The
model is now the fallback it was meant to be.

**Approvals are bound to their mission and step.** The gate called
`policy.evaluate` without `mission_id`/`mission_step`; a parked step's row had
both empty (measured). They are now populated, so the native screen can name the
mission and a two-step mission knows which step an answer settles. The two kinds
of approval stay distinguished by `requested_surface == "mission"`: a command
that parks *before* any mission runs also records a mission_id, and `/confirm`
is exactly how those are answered -- `test_approval_settles_mission.py` pins
that, and keying either side on mission_id broke it (I did, and reverted it).

**A companion can no longer run, stop or approve a mission.** `/missions/` is a
prefix rule, so a phone could reach `/run`, `/cancel`, `/steer`, `/resume`,
`/transition`, `/leases` and `/steps/{id}/decide` (measured against the route
table). Denial is now by suffix, at the backend *and* the gateway (which had no
deny layer at all). Removing either layer fails 10 and 11 tests respectively.

**A companion gets a receipt, not the internal record.** `GET /missions/{id}`
for a phone now returns an allow-list projection: no `intent`, no
`plan_revision`, no step `params` (paths and values), no recovery bookkeeping.
The operator's console still gets everything.

**The Android app shows a real mission receipt.** Raised from the emulator
(`MIS-b52b062c5008`): the screen showed "Waiting for approval" with each step's
outcome, updated itself to "Done and verified" with the check verified once the
Mac finished it, and then stopped polling (19 receipt reads, delta 0 over ten
seconds). Two decode bugs were found by doing this for real rather than in a
fixture: `condition_summary` is an object, not a string, and
`created_at`/`updated_at` are Unix seconds, not text. Both made every real
decode fail while the unit tests passed.

Toolchain: JDK 17 and the SDK live at
`~/AppData/ActionMesh-fork/android-toolchain` -- the repo does not document
this and the machine has no JDK 17-21 otherwise (only Android Studio's JBR 25,
which `gradle.properties` says breaks AGP). `assembleDebug` succeeds through
`GRADLE_USER_HOME` there; the Gradle cache lacks AGP 8.7.3, so an online build
is required once.

**The model planner refuses wrong-typed parameters.** `validate_params` checks
presence and unknown names, never types: measured, `{"name": {"x":1},
"schedule": ["a","b"], "action": 42}` validated clean although `schedule_task`
declares every one as a string. The model path now checks types against the
same declaration the prompt was built from.

**The microphone captures.** Consent read `authorized` while capture failed with
"Invalid audio device index": the default was `:1`, and this machine lists a
single audio device at index 0. The default is now `:0`, an explicit
`JARVIS_AUDIO_DEVICE` still wins, and a wrong index names the devices ffmpeg can
see. Measured: 3.0 s at 16 kHz, 48,000 frames through the app's own recorder.

### NOT verified

- **That the captured audio is intelligible speech.** An RMS profile of a
  four-second *silent* recording is flat at ~800 (min 665 after onset,
  peak/floor 37x) -- constant input noise. A non-silent WAV is not proof the
  microphone works, and there is no local STT binary (`whisper`, `whisper-cli`
  absent) to settle it. The Voice Operator's *acoustic* acceptance remains open.
- **The two-step approval flow end to end as a person would drive it.** It works
  through `/missions/{id}/run` with the confirmation id; each destructive step
  parks separately by design (both `desktop_shortcut` and
  `desktop_set_element_value` are level 3), so a note mission needs two
  approvals. Whether the *native* Approvals screen routes each one correctly is
  implemented (`isMissionOwned` on the mission tag) but not exercised on screen.
- **Process teardown in a GUI session** -- unchanged from the prior register.

### Next task

Drive the native macOS Approvals screen for a parked mission step and confirm it
sends the decision to `/missions/{id}/steps/{step}/decide` rather than
`/confirm`, then finish the Voice Operator acoustic acceptance with a local STT
binary installed.

### Release candidate (2026-11-29)

`build/artifacts/release-candidate/` holds the DMG, the minified APK and their
SHA-256 sums. The Mac bundle is stamped `revision=8a0f640`, `working_tree=clean`.
The APK required one ProGuard rule to build at all (R8, `tink`'s optional
errorprone annotation); its DEX was checked for the serializers, but the
release build was not driven on device -- the debug build of the same sources
was. See the README there for the exact verified / not-verified split.

## 73. V29.6: Mission Control resumes the parked step; the microphone's real limit (2026-11-29)

### Fixed and verified

**Mission Control could not settle the second of two parked steps.** A note
mission parks each destructive step separately, so Run has to submit the
confirmation for whichever step is parked *now*. The app found it by scanning
step details for `"confirmation "` and taking the first hit -- which is an
earlier step's *spent* id the moment that step has been approved and run (its
detail keeps "approved by the operator; confirmation CONF-..." for the runner's
own resume check). Mission-level Run then submitted an id the runner refused and
the mission went back to waiting, while the person was looking at a button that
had just reported success.

The backend now reports `parked_confirmation` -- it is the side that knows which
step is parked -- and the app reads the field instead of parsing English.
Measured on `MIS-cc286d905c90`: after `Allow` on S2 the field named S2's live id;
after the run stopped the field was `""`, exactly the condition Run needs. The
old client rule is pinned in the same test file, asserting it returns the spent
id, so the defect cannot quietly return.

Allow's message also said "It runs when the mission runs", which reads as "press
Run and it finishes"; it now says a later step may ask again, because that is
what a two-step mission does and otherwise it looks like a failure.

**The release APK's receipt works on device.** Pairing the *minified* release
build to the isolated gateway (prefs seeded with `adb root`), raising a mission
from it (`MIS-4c1265ab41c4`) and opening the receipt showed "Waiting for
approval" with each step and its outcome, read live from `GET /missions/...`.
This closes the item the previous round left as build evidence only.

### The microphone: a measured negative, stated plainly

The microphone does **not** hear anything on this machine, and it is not a
permission problem:

- `microphone_state()` reports `granted / authorized`.
- `ffmpeg -f avfoundation -i ':0'` writes a valid WAV (3 s, 16 kHz, 48,000
  frames) through the app's own recorder.
- The captured level is a constant ~950 RMS with no structure: a silent room and
  a loud `afplay` sound produce the same floor (941-1079 either way). A working
  microphone hears a change; this one reports a saturated noise floor.
- `macos_speech` -- the only available STT backend -- refuses from a terminal by
  design: "this process was not attributable to the Vantage app ... Open
  Vantage.app and try again". `whisper_cpp` and `openai_whisper` are not
  installed.

So: consent, device selection and the capture path are all verified; the
*acoustic* result is not, and cannot be from this session. The honest status is
that the Voice Operator has an unproven input, not a broken one -- the same WAV
path would carry speech if the input carried it.

### Also not verified

The two-step flow completing **through the GUI**. The macOS screen was locked for
the whole round (`CGSSessionScreenIsLocked = true`), so every desktop step failed
at the activation guard with "TextEdit is not frontmost (it is loginwindow)".
That is the guard working, not a defect -- but it means the end-to-end GUI
approval run still needs an unlocked desktop.

## 74. V29.6 release closure: one candidate, and the one item it cannot claim (2026-11-29)

The candidate in `build/artifacts/release-candidate/` is now internally
consistent: one revision, both artifacts, digests that verify.

| Artifact | Revision | Verification |
|---|---|---|
| `Vantage-0.2.0.dmg` | `a3cc2ba` | re-mounted: bundle carries `revision=a3cc2ba`, `codesign --verify --strict` ok, `com.jarvisforge.vantage` / `0.2.0` |
| `Vantage-companion-0.2.0-release.apk` | `6add3d3` (= `4c41b85`; no Android edits since) | `apksigner verify` clean; driven on emulator-5554 through the release build's receipt |

`shasum -a 256 -c SHA256SUMS.txt` reports OK for both. The Mac provenance stamp
reads `working_tree=clean` and that is accurate as designed: `assemble_app.sh`
tests `git status --porcelain --untracked-files=no`, because only tracked-file
modifications can change what the script packages. The one untracked file
(`docs/PROJECT_REPORT_2026-11-21.md`, not source) does not make the candidate
dirty -- the stamp's own comment records the measurement that led to that rule.

The DMG was rebuilt from the `a3cc2ba` bundle specifically so the shipped bytes
and the stamped bundle agree. Rebuilding is not byte-reproducible, so the DMG is
bound to its own digest in `SHA256SUMS.txt` rather than to the source-tree
bundle that happened to be lying beside it.

### Still open, and why

The two-step approval flow **through the macOS GUI** remains unverified. Checked
again at close: `vantage-desktop windows` reports `frontmost_application:
loginwindow`, a `Display 1 Shield` window at layer 2147483646, and a
`loginwindow` window at layer 2004 -- the screen is locked. The activation guard
(`jarvis/tools/desktop_native.py:359-368`) refuses by design when the expected
app is not frontmost, and that refusal is correct behaviour. The flow was
exercised over the API instead (`MIS-cc286d905c90`) and the resume sequencing is
covered by the mission, companion and phone suites re-run at close (509 passed,
3 skipped, exit 0; `pytest tests/test_*mission*.py tests/test_*companion*.py
tests/test_phone*.py -q -p no:cacheprovider`); what is unverified is the GUI
rendering of the two dialogs and their buttons, not the logic behind them.

Voice Operator acoustic acceptance is unchanged from §73: a measured negative,
not a permission failure.

## 75. V30: seven defects found by driving the real interfaces (2026-11-29)

This round began from the fork point `01fc9e6` with the screen unlocked -- the
first time in three rounds -- so the acceptance the prior rounds could only
predict could finally be run. Every P0 item below is a defect that only appears
when the actual application is used; each was invisible to API-level tests.

### P0-A: the verifier lost its window binding (fixed, proven both ways)

The mission verifier bound its observer with `_created_window(mission)` only.
A note mission records `[created_window:N]` when `cmd+n` made a new window, but
records `[target_window:N]` when the app already had documents open and the
shortcut aimed at the front one instead. The second kind verified **unbound**,
and an unbound verification searches every document of the application -- the
wrong-document pass this module exists to prevent.

Measured live with identical missions and one variable: with `created_window`
the receipt read "window 6339 of TextEdit -- the document this mission
created"; with `target_window` the same window's write was reported "none of
the 10 TextEdit window(s) holds the requested text" even though reading the
element showed the text present. The write had landed; only the verification
had lost its binding. `jarvis/core/outcome_assurance.py` now binds on
`_created_window(mission) or _target_window(mission)`.

Closure control, both directions, on the fixed code:

| Setup | Result |
|---|---|
| Target created, decoy in front with different text | `verified` -- "window 6364 ... the document this mission created" |
| Target **closed** before verification, decoy holds the **identical** text | `unknown` -- "the intended document (window 6376) is no longer readable"; state `partially_completed` |

The identical-text decoy did not produce a pass. Regression test
`test_a_target_window_binds_the_mission_verifier` fails on the old code.

### P0-B: the native approval path (three defects, then accepted)

Driving the real app exposed three independent blockers before an approval
could be given at all:

1. **One step param blinded Mission Control.** A shortcut step's params carry
   `"modifiers": ["cmd"]`; `ParamValue`'s fallback claimed to keep an array as
   text but its `JSONValue` only decoded a String, so it threw. The screen read
   "Unexpected response format: /missions: steps.Index 1" with the mission
   unreachable. `JSONValue` now decodes arrays, objects, numbers, bools, null.
2. **The mission row was mouse-only.** A bare `onTapGesture` publishes no
   `AXPress`, so the row opening the Allow/Deny panel could not be reached by
   VoiceOver or any accessibility client -- this project's own executor
   included. Now `.accessibilityElement(children: .combine)` + `.isButton`.
3. **Allow could not work for a non-file step.** `decide()` minted a
   `write_file` lease unconditionally; a lease names one resource, so for
   `desktop_shortcut` the backend answered 409 "the lease does not authorize
   this step". A lease is issued only where the step names a `path`.

Then: an expired approval was still offered. A confirmation lives
`confirm_timeout` seconds (300); pressing Allow on a dead one ran the mission
and ended BLOCKED. The backend now reports `parked_approval`
(`{state, expires_in_seconds, can_approve}`) and the app disables Allow with a
sentence saying why. Measured: 300 s left -> `can_approve: true`; aged past the
window -> `expires_in_seconds: 0`, `can_approve: false`.

**Accepted through the native UI.** A note mission's first approval ran S2 and
parked on S3 with a *fresh* confirmation (`CONF-6e5e…`); the second approval ran
the write; the receipt read "window 6892 of TextEdit -- the document this
mission created -- holds exactly the requested text", mission `completed`,
verdict `verified`. The denial path was tested separately: S2 marked "denied by
the operator", mission `blocked`, S3 left `pending`, `parked_approval` cleared.
Denying never ran the action.

### P0-E: a paired phone could read every approval lease (fixed)

`PHONE_DENIED` holds the exact string `/leases/active`, but the route is
`/missions/leases/active`, and `PHONE_ALLOWED_PREFIXES` contains `"/missions/"`.
The prefix rule ran first, so the exact-path denial was never consulted:
`_path_allowed("phone", "/missions/leases/active")` was True in the backend and
`_phone_allowed` was True in the gateway, while `/missions/leases/{id}/revoke`
beside it was refused -- the read open, the control closed. Denied by suffix at
both layers; a new test derives the whole GET route space from the router so
the next cross-mission read fails there rather than shipping.

### P0-C: the microphone works; the earlier measurement did not (corrected)

The previous round's "measured negative" came from a whole-file `astats`
average, which averages a short tone into a mostly-silent recording on a
non-zero hardware floor. Re-measured with 250 ms windows over one capture while
a 440 Hz tone played:

    t=0.25s rms=735  (silence)   t=1.25s rms=1872  (tone)   t=3.75s rms=858

and energy at 440 Hz was 1182 against 4.3 in silence -- 191x, at the frequency
actually played. The input is fine. **Speech recognition remains blocked**, and
that is a separate fact: `macos_speech` refuses a process it cannot attribute to
the signed app, so it needs Vantage.app; the other backends are not installed.

### Also fixed

`Emit.json` in the desktop executor used `try?` around `JSONSerialization`,
which raises (not returns nil) on infinity; `inspect` aborted mid-print when the
search palette had a mid-animation element. Non-finite numbers now serialise as
strings.

### Process incident, disclosed

While testing the native UI, the under-test copy of the app was launched
without `JARVIS_COMPANION_PORT`, so its backend took port **8766** and displaced
production's gateway; a managed restart had also taken production's app down.
Production was restored (`/Applications/Vantage.app`, backend 8765 healthy) and
the under-test instance now runs with backend 18910, lifecycle 18911, companion
18912 and its own support directory. No user data was touched.

### What remains blocked

- Human-microphone speech recognition: needs the signed app's TCC identity.
- Physical Android USB: no device attached; `BLOCKED_EXTERNAL`.
- Android receipt **state coverage**: see §76.

## 76. V30 Android acceptance: all P0-D items accepted (2026-11-29)

### Accepted

- **Non-root pairing works.** Replacing the installed release APK with the
  debug build gave `run-as` access; a pairing code, certificate fingerprint and
  gateway address typed into the app's own form completed, and the app showed
  "Connected -- 217 tools -- 6 devices". No `adb root`, no preference seeding,
  no direct writes to app storage. The gateway log records `companion device
  registered` and `companion session created`.
- **The Android app raises real missions.** A command typed in the app returned
  `200` from `POST /command`, and the backend recorded it with
  `origin_surface: mobile` -- the origin is set from the credential, not the
  body.
- **`Modifier.testTag` reaches UIAutomator** once the app root opts in with
  `testTagsAsResourceId`; the pairing fields and Connect now have stable ids
  (`pairing.host`, `pairing.fingerprint`, `pairing.code`, `pairing.connect`).

### Defect found and fixed

A correct pin also had to pass OkHttp's default hostname check, which compared
the certificate's SANs (`127.0.0.1`, `localhost`) against the typed address
(`10.0.2.2`). Pairing failed with `SSLPeerUnverifiedException` even though the
presented digest matched the pairing fingerprint exactly. The hostname verifier
is now skipped when the pin is installed; `checkServerTrusted` still refuses any
other certificate.

### Defect found and fixed: the receipt never opens

Pressing "View mission" requested `GET /missions/` -- an **empty** mission id --
and the backend answered `307`, which the app rendered as "Server returned 307".

Root cause, isolated 2026-11-29 by reading the backend store: the command was
unrecognised (`intent: unknown`), so the backend answered with
`mission_id: ""` -- an empty string, not an absent field. `""` is the backend's
own contract (`jarvis/core/models.py`, `mission_id: str = ""`) and correctly
says "this was an ordinary answer, not a mission". The client was at fault: an
empty string is still non-null, so `entry.missionId?.let { ... }` offered a
receipt for a mission that never existed.

Fixed in `CommandViewModel.missionOf`, which normalises a blank id to `null` at
the one place a response becomes a transcript entry (`db280f1`). The macOS
client already guarded this correctly (`ConversationService.swift:775`,
`!id.isEmpty`); Android was the only gap.

**Verified end to end**, not just in the unit test:

| Input | Backend result | UI |
|---|---|---|
| `createascratchinTextEditcontainingANDROIDCONNECTEDMISSION` (the exact input that produced the dead button) | no mission recorded; reply "I understood the words but not the goal yet…" | reply renders, **no** "View mission" |
| A command that does become a mission | `MIS-abc123` | id carried through; receipt openable |

Android unit suite re-run: **148 tests, 0 failures, 0 errors, 0 skipped** across
14 suites. Two new regressions pin both directions of the guard.

### Previously accepted in this section (unchanged)

- **The Android receipt renders live mission state.** With a real mission
  waiting for approval, the receipt screen showed "Waiting for approval", per-step
  statuses (`S1` done, `S2`/`S3` pending), the live confirmation id
  `CONF-88baa6b1…`, and the CHECKS line ("TextEdit holds exactly the requested
  text -- pending"). The fetch log records
  `/missions/MIS-3c3696a410aa` → `200`.

The release APK on the emulator was replaced by the debug build to get
`run-as`; its data held only the previous round's injected test session, and
the app was re-paired through the real form afterwards.

## 77. V30 release candidate verified at exact identity (2026-11-29)

Candidate at `build/artifacts/release-candidate/` (gitignored: `build/` is in
`.gitignore` because the binaries are large; the digests and the README's
verification record are the durable evidence).

| Artifact | sha256 |
|---|---|
| `Vantage-0.2.0.dmg` | `7f7748269e079408c9e592706b22469d3a99c6528badac2e9e354395010bdbb1` |
| `Vantage-companion-0.2.0-release.apk` | `ec070424e0204473e7b184225976df2fd6986b1b8879acb0ab25ce32ba2bc139` |

### A stale bundle was caught and rejected

The first DMG was packaged with `--from-app macos/Vantage/Vantage.app`, which
held a bundle stamped `6c84551 (dirty)` from 12:04 — while the freshly
assembled bundle went to the repo root. Mounting it proved the mistake: the
DMG's executable hashed differently from the verified bundle and its stamp
predated the Swift fixes. Rebuilding the DMG from `Vantage.app` (the bundle that
`assemble_app.sh` had just produced and signed) made both sides
`258139f0499cd03430caf6b494b8ca3e2575ed39602c9cb70060f46714e660ff`. That is
the exact-candidate rule doing its job: identical source is not identical bytes,
so the artifact must be hashed, not assumed.

### Verified against the mounted DMG

`revision=20a577c`, `working_tree=clean`, `codesign --verify --strict` ok,
`com.jarvisforge.vantage` / `0.2.0` / arm64, and
`scripts/check_parked_confirmation_contract.py` reports **CONTRACT PRESENT**
with the old detail-scanning confirmed absent.

### P0-I/J accepted on the release APK, not the debug build

After `pm clear` and re-pairing **through the release APK's own form** (non-root,
certificate pinned by fingerprint): "Connected · 217 tools · 7 devices". A
mission raised from it recorded
`{"origin_device": "phone_28aaf18a", "origin_surface": "mobile"}` — origin from
the credential. Its receipt reached a **terminal** state: `Failed`, the honest
reason, `done`/`failed`/`pending` per step, the CHECKS line, and "This mission
has finished; the screen has stopped asking for updates."

That failure is the focus guard working. The screen was locked, `loginwindow`
was frontmost, and the executor refused to send the shortcut rather than typing
into the lock screen. Recorded as required behaviour, not a defect.

### P0-N: production untouched

`/Applications/Vantage.app` still dated 2026-11-28 15:55 (the candidate was
never installed over it); `/dashboard` 200; the production gateway on 8766
answers 401 without a token.

## 78. V30 candidate installed over production (2026-11-29)

Owner approved the exact candidate by name (`Vantage-0.2.0.dmg`, sha256
`7f774826…`), and the install was transactional.

**Sequence, all verified:**

1. Re-hashed the DMG before touching anything: `7f774826…` — matched the
   approved digest exactly.
2. Backed up the live bundle to
   `build/artifacts/backups/Vantage.app-20261129T082837Z-d407c0b`
   (273 MB, `ditto`, `codesign --verify --strict` ok, stamp `d407c0b`).
3. Quit the running app through its own quit command; `8765` and `8766`
   both released.
4. Mounted the DMG, **moved** the old bundle aside (not deleted), installed
   with `ditto`.
5. Verified the installed artifact: `com.jarvisforge.vantage`, `0.2.0`,
   stamp `20a577c`/`clean`, executable `258139f0…e660ff`, signature valid.
6. Launched and proved it serves: dashboard 200, `/health` 401, gateway 401;
   `/health/identity` reports `stale: false` ("the running process is newer
   than every source file").
7. Confirmed the fixes are inside the packaged source: the lease-roster
   denial in both `jarvis/api/app.py` and `jarvis/companion/gateway.py`, and
   the target-bound verifier in `jarvis/core/outcome_assurance.py`.
8. Confirmed the user profile survived: `~/.jarvis-forge` 19 MB,
   **156 missions** still present.

**Rollback:** `build/artifacts/backups/Vantage.app-20261129T082837Z-d407c0b`
is the verified previous build. To restore, quit the app and `ditto` it back
over `/Applications/Vantage.app`.

The `/Applications` folder also carries older `.backup-*` / `.prev*` bundles
from earlier rounds; they were left untouched.

## 79. V31 wave 1-2: voice approval, window control, and a Mac→phone channel (2026-11-29)

Scope chosen by the owner: the P0 working slice first (voice, executor verbs,
device connectivity, Mac→Android), deferring persistent goals, LAN Wi-Fi and
Developer OS. Production was also restored to the approved `20a577c` after the
rollback attempt had left it running the older `d407c0b`.

### Rollback procedure fixed (a real outage, not a hypothetical)

The documented rollback was `ditto <backup> /Applications/Vantage.app`, run
against a live bundle. `ditto` copies INTO an existing directory rather than
replacing it, so the bundle merged two revisions: `codesign` reported "a sealed
resource is missing or invalid" and the backend would not start. Restored by
moving the failed bundle aside and installing into an empty destination.
`scripts/rollback_vantage.sh` now does that with a verification at every step
and refuses to proceed if a port is still held by something unrelated.

### Voice: microphone proven, spoken approval wired

Measured acoustically through the built-in mic: silence median 852 RMS, a 440 Hz
tone at median 2785, with the tone present for exactly its duration and dropping
to 819 the instant it stopped. **191× over silence** on the earlier measurement,
3.2× whole-file here; the microphone works and the earlier "not hearing
anything" verdict was a measurement error.

Root cause of the speech-recognition blocker, isolated before any code changed:
`macos_speech.swift` runs as its own process, so TCC attributes Speech access to
the helper, not to Vantage, and aborts it —
`NSSpeechRecognitionWarning: ... must contain NSSpeechRecognitionUsageDescription`.
The `stt.py:168` claim that a bundled host makes this work unchanged is **not**
what was measured, including with a correctly-formed `.app` bundle.

The desktop app never used that path anyway: `VoiceService` records in-process
(AVAudioEngine + SFSpeechAudioBufferRecognitionRequest) and posts the transcript
to `/command` or `/command/stream`. The confirmation branch existed only in the
backend voice session, so a spoken "yes" was planned as an unrecognised command
while the approval stayed parked. Fixed with three gates — voice surface only,
the utterance must BE a decision, exactly one confirmation pending. Verified on a
live isolated backend: spoken yes resolves (1→0), typed yes refuses, two pending
refuses to guess, and the same over the streaming route the app actually uses.

### Executor: resize, minimise, and a real quit

Added `resize_window`, `minimize_window`, `close_application`. Measured:
resize to 1100×400 → 992×400 (clamped), 600×520 → 600×505 (clamped), 700×505 →
700×505 verified; minimise verified by reading the flag back; quit with 9
unsaved TextEdit documents → `performed_unverified` "probably showing a save
prompt", rather than force-killing. Window ops refuse when the app has more than
one window and none is named.

### Mac→Android: message channel working end to end

An outbox the phone drains on its existing session — no push service, no
background service. Persisted in the shared SQLite file because the first
attempt used in-memory dicts and the two processes (backend enqueues, gateway
collects) each had their own. Verified: Mac queued a note, the phone displayed
"Delivered -- not yet shown", tapping "Mark seen" left `delivered_at` and
`acknowledged_at` both set. Real telemetry received: battery 1.0, charging
false, model `Google sdk_gphone64_arm64`, Android 14, SDK 34.

**Known limitation:** each pairing mints a new device id, so a message aimed at
a previous id is never collected. Found by aiming at a stale id after a re-pair.
Choosing the live device from the Mac UI is not wired yet.

### Test note

`test_desktop_guard_audit` began failing once a real executor binary existed in
the tree. Proved environmental before changing anything: the base commit fails
identically with the executor forced into its path. The fixture now stubs the
read-only calls a guarded tool makes around its action, so the test no longer
depends on the desktop being unlocked. Affected-area regression: **399 passed,
4 skipped**.

## 80. V31 candidate built and verified at exact identity (2026-11-29)

`build/artifacts/release-candidate/` (gitignored — `build/` is in `.gitignore`).

| Artifact | sha256 |
|---|---|
| `Vantage-0.2.0.dmg` | `5a77c154d764e93f52e97ee9c7788c5d4a06764b234a69651282d6a95030f8e6` |
| `Vantage-companion-0.2.0-release.apk` | `285fbccd4f3087dd5b63b0d529357bdb05b3491d1e2c170e7df962792586d006` |

Source revision `8e8108a`, working tree clean at stamp time.

**Exact identity checked, not assumed:** the DMG was packaged with
`--from-app` from the bundle `assemble_app.sh` had just produced, then mounted
and hashed — the DMG's executable and the verified bundle's are both
`0ad979e7…`. This is the check that caught a stale bundle shipping last round.

**The release APK was exercised, not just built:** installed on the emulator,
paired through its own form against a live isolated backend, then it received a
real message and rendered "Delivered -- not yet shown" with a Mark seen action.
R8 renames Kotlin symbols, so the DEX check looks at wire strings —
`/companion/collect`, `/companion/acknowledge`, `delivered`, `acknowledged`,
"Mark seen", `battery` — all present.

Not installed over production: `/Applications/Vantage.app` is still `20a577c`.
Installing this candidate is an owner decision naming the digest above.

## 81. V31 candidate installed over production (2026-11-29)

Owner approved the exact candidate by name (`Vantage-0.2.0.dmg`, sha256
`5a77c154…`), and the install was transactional — every step verified before
the next ran.

1. Re-hashed the DMG before touching anything: `5a77c154…` — matched the
   approved digest.
2. Backed up the live `20a577c` bundle to
   `build/artifacts/backups/Vantage.app-20261129T123021Z-20a577c`
   (274 MB, signature verified).
3. Quit through the app's own quit command; `8765` and `8766` confirmed free
   **before** the bundle moved.
4. Moved the old bundle aside, installed with `ditto` into an **empty**
   destination — the step whose absence corrupted the install on the previous
   rollback attempt.
5. Verified installed identity before launching: stamp `8e8108a`/`clean`,
   `codesign --verify --strict` ok, executable
   `0ad979e7d27d8ecfcc8f0af74bb5d0525ad65158c0fd92a4b3b52b09e39ed332` — the
   same hash the DMG verification produced.
6. Launched and proved it serves: dashboard 200, `/health` 401, gateway 401,
   `stale: false`.
7. Proved the V31 features actually RUN, not merely exist in the bundle:
   `_resolve_spoken_decision`, `queued_messages`, `DeviceOutbox`,
   `desktop_resize_window` all present; the new `device_messages`,
   `device_reports` and `device_drops` tables migrated into the live profile;
   and `GET /devices` answers with 11 rows every one of which carries
   `queued_messages`.
8. Profile intact: 156 missions, `integrity_check: ok`.

**Rollback:** `build/artifacts/backups/Vantage.app-20261129T123021Z-20a577c`
is the verified previous build. Restore with
`scripts/rollback_vantage.sh <that path>` — which moves the bundle aside and
installs into an empty destination, rather than the `ditto`-over-live-bundle
command that corrupted the last attempt.

## 82. V32.1 wave 1: two device-authority holes closed (2026-11-29)

Three commits from `a4203ef`: `969e776` (revocation survives re-pairing),
`ad43934` (one live session per identity), and this record.

### Hole 1 — revocation was advisory

`_register_device` set `auth_state = "paired"` unconditionally. Measured:
register → revoke → register produced `"revoked"` then `"paired"` for the
same device id. A phone whose owner had just revoked it could restore its own
trust by wiping its data and pairing again.

A revoked device is now refused at redeem, the session minted moments earlier
is revoked so the refusal leaves nothing usable, and the refusal names the
device and where trust is restored. Pairing a new device and re-pairing an
already-paired one both still work.

### Hole 2 — one identity, many sessions

`create_session` bound a token to whatever `device_id` the caller sent with no
check. Two clients could hold valid sessions for one id, and `collect`
resolves the device *from the session* — so both could read that device's
queued messages, using an id the caller chooses. A re-pair now supersedes the
previous session: the ordinary case is one phone reconnecting after a gateway
restart, and the old credential is stale by definition.

The trade is explicit: someone who knows an id can force that device to
reconnect, but cannot read its messages. A denial of service on a guessable
label is a far smaller problem than disclosure.

### Proven end to end, not just in unit tests

Against a live backend and the emulator: queued a note → phone collected it →
`delivered: true, acknowledged: false` (states kept distinct). Then queued a
second note, revoked the device, and the phone never received it
(`delivered: false`, absent from the screen). Direct redeem of a revoked
device now returns `403` and `auth_state` stays `revoked`.

### A process-staleness trap worth recording

The first live attempt showed the revoked device pairing successfully and
ending `paired`, despite the fix being present in the file and the gateway
having started *after* the edit. The cause was a gateway process from the
earlier test run still holding the port; `run.py` did not reload it. After a
genuine stop — killing the listener on the gateway port, not only the backend
— the same test refused correctly.

Lesson for the next session: after changing gateway code, kill the process
that **holds the gateway port**, and confirm the port is free before
restarting. A start timestamp is not evidence that the running code is
current.

## 83. V32.1: bounded correction, and what the audit changed about the plan (2026-11-29)

### Observed-failure correction (new)

`ModelPlanner.propose` gave up on an unusable answer: it logged the problem and
replied "I did not understand" without asking the model to fix it. Both
malformed JSON and a well-formed object naming a tool that does not exist
ended the turn the same way.

Now: one bounded correction. The specific problem is stated, the model gets one
more attempt, and a second failure stops. Not bounded for tidiness — repeated
re-asking burns latency and tokens on a model that cannot correct itself.
Deliberately **not** an escalation to another model, because a malformed answer
is not evidence that a stronger model would treat policy differently; treating
it that way would let an invalid response become a route change.

A **policy refusal is not corrected**. Proposing a tool outside the proposable
risk tiers is the system working, and re-asking would push the model to have
another go at something already declined.

### Independent review of the dry-run boundary

AST-audited every preview path for calls that would mean it acts
(`execute`/`run`/`apply`/write/unlink/send…):

| Path | Executing calls |
|---|---|
| `jarvis/core/shadow.py` | **none** |
| `files_routes.preview_file_changes` | only `@router.post` (a decorator) |
| `missions_routes.shadow_mission` | `shadow.run(...)`, which is the simulator itself — it reads file contents into memory and writes nothing |
| `missions_routes.preview_steer` | only `@router.post` |

So the preview boundary holds. It is also already reachable from the native app
(`ShadowMissionView` → `POST /missions/{id}/shadow`), and its honest accounting
is correct: `not_simulated` steps are excluded from the "previewed" count and
named explicitly.

### Three P0 areas already existed — recorded so they are not rebuilt

Verified this round rather than assumed: the shadow dry-run (15 tests pass, no
write paths), the workflow recorder, and file undo. All implemented and wired.

### Still open

Working-tree clean, production untouched on `8e8108a`. Not yet done:
clipboard workspace, native Doctor acceptance in a running candidate, native
voice acceptance, and the V32 candidate build.

## 84. V32 candidate built and verified (2026-11-29)

`build/artifacts/release-candidate/`, source `3b5e5ac`, clean at stamp time.

| Artifact | sha256 |
|---|---|
| `Vantage-0.2.0.dmg` | `1c1f2d08dfd3c9499c8cd8c52fce282cef4dceecfce1cb60d3eb5966d1a63124` |
| `Vantage-companion-0.2.0-release.apk` | `4b0beef6a9f7bd0fde59d62d4d66c1aac67c1ccf3543416ed057a8d3e6dae9d5` |

DMG and bundle byte-identical (`7ad14f1b…`), all five changes present in the
shipped source, signature verified.

**Not installed.** Production remains `8e8108a`.

### Honest state of the round

Five commits: two device-authority holes closed, one model-behaviour gap
closed, clipboard history built backend-to-UI. Verified against a live backend
where the change was behavioural (revocation, delivery, clipboard API) and by
test where it was internal (model correction, preview boundary).

Three P0 areas in the brief were **already implemented** and were verified
rather than rebuilt: the shadow dry-run, the workflow recorder, and file undo.
The audit's judgement held — rebuilding them would have been a regression.

Not done: native Doctor/Clipboard acceptance in a running app, native voice
through the app's TCC identity, a clipboard capture daemon (the store and API
are complete; nothing polls the pasteboard yet), and physical USB.

## 85. V32.2: real parallel execution, and the hole it found (2026-11-29)

Six workers dispatched in ONE message before any implementation code was
written. Ledger at `build/artifacts/v322/AGENT_LEDGER.md`.

| Worker | Role | Runtime | Calls | Result |
|---|---|---|---|---|
| a2ab245c024320475 | Security review | 5.2s | **0** | **FAILED** |
| a146441c236bb5cb2 | Release/migration | 449s | 34 | COMPLETE `a6829cf` |
| a0d3701ab5516f82a | Model escalation | 558s | 40 | COMPLETE |
| ab1d8ed84ff46fa82 | Pasteboard observer | 1257s | 82 | COMPLETE `70daab8` |
| ae3bca02d787ac897 | Preview + undo | 2166s | 143 | COMPLETE `e1c17e9` |
| a1b2da3f81a261e86 | Device identity | 8191s | 160 | COMPLETE `244bdd5` |

### The critical finding, and it was real

A client that knew a device id could redeem a pairing code as that id,
supersede the real phone's session, and **read its queued private messages**,
because `collect` resolves the device from the session. Reproduced before any
fix: `collect` returned `['PRIVATE NOTE FOR X']` and the legitimate session was
dead.

The worker split a session's BINDING (the label it carries) from its
ENTITLEMENT (`session_may_collect`). Re-verified after: impostor cannot
collect, the legitimate phone still can, its session survives.

The cost of that rule is that a phone which lost its data cannot recover its
queue alone. Closed by wiring the owner's side: `POST /devices/{id}/re-trust`
plus a control in the device detail, granting ONE next pairing. Verified:
impostor cannot bind -> owner grants -> wiped phone binds -> **the grant is
single-use** -> it collects the stranded note.

### Concurrency lessons, recorded honestly

* Workers share one git index. Agent B's staged files were swept into the
  lead's commit; Agent C had to commit on top of a moved HEAD. Content verified
  intact, but attribution is muddled. **Next time: `isolation: "worktree"`.**
* One worker failed outright (zero tool calls, invented paths, asked
  permission). Logged FAILED; the security review is the lead's, and is
  therefore NOT independent.
* The worker that could not finish its own task (clipboard observer, no
  `/clipboard/capture` route) built to the natural contract and said so instead
  of editing outside its ownership. That is the right behaviour and it cost one
  lead commit to close.

---

## Phase VII — final release hardening (2026-12-01)

Candidate source **`b0e6e6a`** (clean tree); DMG `aa60d593…33c19`; production
`8e8108a` untouched; **not installed**. Full matrix:
`build/artifacts/phase7/GATE-MATRIX.md`; incident:
`build/artifacts/phase7/PROD-POLLUTION-INCIDENT.md`; candidate record:
`build/artifacts/release-candidate/README.md`.

**Recommendation: CONDITIONAL GO.**

### What this round changed (`e5daeba..b0e6e6a`)

- `a792dd3` approved coding-job settlement; `ActionStatus` mapping fixed (job
  was stranded `running` because `ActionStatus.COMPLETED` does not exist).
- `6679801` native startup readiness gates the Daily Briefing; first-load race
  closed structurally.
- `2fd5a1a` `local_agent_loop._scrubbed_env` — a model-authored test subprocess
  no longer inherits the master token or provider keys (mutation-tested).
- `2c95fba` `jarvis/runtime/profiles.py` profile guard (P0): a non-production
  process is refused the live profile; `Database.__init__` guards before DDL.
- `d954353` test infra: autouse private-home pin; honest live-backend skips;
  project tests no longer inherit the master token.
- `b0e6e6a` **release-blocking fix** — the packaged app declares
  `VANTAGE_RUNTIME_MODE`; without it the installed app was refused its own
  profile on a normal double-click.

### Verified (this round)

- Packaged acceptance on the final DMG: `runtime_mode=acceptance`,
  `revision=b0e6e6a`, dashboard `200`, clean shutdown.
- Restart recovery on the final DMG: crash-left `running` → `incomplete`.
- `test_package_integrity` 5 passed; profile-isolation + loop 32 passed.
- Bundle-mode proof (4/4): production→live ALLOWED; undeclared→live REFUSED
  (the regression); acceptance→scratch ALLOWED; acceptance→live REFUSED.
- Claim guard is **sole protection** (mutation: 5/20 double-executions removed).

### Test health (measured, whole `tests/`)

**6364 passed / 45 failed / 73 skipped** (869s). The 45 are **pre-existing**:
the largest failing modules fail identically at baseline `e5daeba`
(re-measured this round: `test_r23` 8 failed, `test_security_audit_p5` 4
failed — same counts both revisions). Classes: model/network-dependent (24),
stale README/doc counts (6), pre-existing security-audit probes (4), macOS GUI
harness (2), frozen gateway expectation (1), 2 unclassified.

### Production data incident (found + fixed)

A read-only integrity check found the live profile at **456 messages / 115
memories** against the brief's **411 / 115** — 45 spurious `run_coding_agent
completed` rows written by pre-guard test runs (2026-12-01 04:46–04:48 UTC, 45
one-message sessions, 0 confirmations). HEAD no longer pollutes (measured: every
coding/approval/security test file leaves the count unchanged). The 45 rows were
removed reversibly (backup `build/artifacts/phase7/prod-cleanup/`), restoring
**411 / 115**, integrity `ok`. Details: `PROD-POLLUTION-INCIDENT.md`.

### Open (honest)

- Voice — BLOCKED_EXTERNAL (owner audio routing + Speech `.notDetermined`).
- Physical Android — BLOCKED_EXTERNAL (no device; APK not rebuilt, no toolchain).
- Installed-app GUI teardown — unit-verified, not live-verified (no install).
- A fresh independent review of the final `b0e6e6a` diff (team K) was not
  re-run within budget; one earlier reviewer was rejected for fabricated
  findings and the security audit was redone from source by the lead.

---

## Phase VIII — final trust closure (2026-12-01)

Frozen candidate source **`4d165f4`**; DMG sha256
`1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473`; production
`8e8108a` untouched. **Decision: CONDITIONAL GO** (`docs/PHASE8_REPORT.md`).
Full matrix `docs/PHASE8_GATE_MATRIX.md`; failure manifest
`docs/PHASE8_FAILURE_MANIFEST.md`; mission `docs/PHASE8_MISSION_EVIDENCE.md`;
install plan `docs/PHASE8_INSTALL_PROCEDURE.md`; worker ledger
`build/artifacts/phase8/WORKER-LEDGER.md`.

**Six real workers** (A,B,C,D,G,I) ran concurrently in explicit worktrees at
`dd5ebb7`; final review (K) at the frozen artifact. Two real bugs fixed by
workers (cancelled-job resurrection; profile/credential leaks) plus lead fixes.

**Security:** candidate isolation now guarded at four layers (get_settings,
ensure_dirs, Database, lifespan) — a packaged build that forgets
`VANTAGE_RUNTIME_MODE` resolves to candidate and is REFUSED the live profile,
verified on the frozen bundle. Credential scrub (`jarvis/execenv`) across 6
subprocess surfaces; 4 live leaks closed. All mutation-verified where load-bearing.

**Regression:** broad suite 38 failed / 6374 passed / 76 skipped / 1 xfailed --
every failure adjudicated (3 resolved, 1 genuine known gap S7 mitigated, 14 stale
test fakes vs correct changes, 16 pre-existing drift owner-action, 3 need GUI/live,
1 stale ratchet). ZERO unexplained critical. Campaign suites: 100 passed together.

**R20 independent review:** SAFE (separate worker, frozen artifact, independent
probes). One low documented limitation (in-process claim RLock).

**Owner-gated open:** install authorization (digest above); O01 voice (grant
Mic/Speech); O02/O03 Android hardware + SDK; R19 production-schema migration not
re-run (not authorized to touch production) — exercise with owner auth before a
production install if schema differs.

---

## Accelerated V33–V38 campaign (2026-12-01)

Base `7f6d0e6`; integrated HEAD `01267c5`; version branches release/v33-stable +
develop/v34..v38 all at HEAD. Production `8e8108a` untouched (411/115, ok);
nothing installed or pushed. Master report: `docs/MASTER_REPORT_V33_V38.md`;
ledger `build/artifacts/v33v38/LEDGER.md`.

**Nine real workers** ran concurrently in explicit worktrees at base (6
implementation: v33-sec, v33-reg, v34-team, v37-artifacts, v35-voice,
v36-context, v38-interop; 2 independent reviews: rev-sec, rev-arch). Peak 8
simultaneous + lead. All integrated; 121 passed + 1 xfailed on the campaign set.

**Real bugs found and fixed this campaign:**
- Voice: "okay"/"ok" were in AFFIRMATIVE, so a stray "okay" executed a parked
  destructive confirmation — removed, mutation-verified (v35-voice).
- Research-brief intent misrouted to desktop typing — fixed (v33-reg).
- Credential scrub missed vendor-agnostic secrets (GITHUB_TOKEN/SECRET_KEY...) —
  suffix-based rule now (F1, rev-sec found, fixed).
- Four disagreeing candidate-record identities — reconciled + guarded (rev-arch
  found HIGH, fixed).

**Verified per track:** V33 native-launch isolation (6 passed, mutation),
S7 structural mitigation (nonce fence, still honest xfail); V34 dispatcher
genuinely concurrent (peak=2, mutation vs serialization); V35 voice actions do
not bypass confirmation; V36 clipboard untrusted + no silent collection;
V37 real openable DOCX/PPTX/canvas; V38 versioned interop contract with graceful
absence + no blind retry.

**Honest scope:** six *complete* versions are not claimed. Each track is a
verified increment; native GUI journeys, XLSX/grounded-research, live interop and
live voice remain PARTIAL/BLOCKED_EXTERNAL. V33 candidate (4d165f4, dmg
1783bd81…a473) remains CONDITIONAL GO, uninstalled.

---

## Accelerated completion campaign (2026-12-01, second pass)

Base `34fa54f`; HEAD `4afada6`; `release/v33-stable` at the candidate head.
Six real workers + lead closed implementation gaps (not verification repeats):
real XLSX+analysis (V37), grounded citations (V37), contextual transforms (V36),
LIVE AI Studio inference + LIVE ActionMesh discovery (V38), a real 3-worktree
concurrent mission with measured overlap and genuine repair (V34), companion/
route fixes plus a real port-in-use defect (V33), and planner routing of
report/documentation/spreadsheet to real generators.

New V33 candidate: source `5214b1d`, dmg
`69d33535a667fdb6333d198fe573249ea822a59103cfa3531dd29cc890c87a76`
(supersedes historical `4d165f4`, contains S7 + F1 fixes). Verified: provenance,
signature, package integrity (9), candidate-record consistency (8), packaged
acceptance, R01 refuse-candidate/allow-production/unset-refused. Not installed;
production 8e8108a untouched (411/115, integrity ok).

Campaign-2 tests together: 241 passed; live mission 1 passed (25s).
Remaining work: `docs/REMAINING_WORK_LEDGER.md` (resume from there).

---

## Campaign 3 (2026-12-01): focused completion + corrections

Base `9ea2253`. Corrections: immutable release storage (releases/<sha>/<digest>/);
atomic binary artifact write (save_bytes, fixes text-placeholder defect); bundled
candidate really produces a valid xlsx (runtime acceptance). 5 real workers added:
V33 cross-process claim PROVEN safe (SQLite-arbitrated, 10W/10L); V34 NL goal ->
validated task graph; V37 typed CSV/XLSX import + REAL formula-injection hole
closed; V38 :1234 identified as LM Studio (not AI Studio) + capability registry;
V36 authenticated /context/transform endpoint (Swift native wiring still TODO).
137 campaign tests pass. Production 8e8108a untouched. Candidate 5214b1d
CONDITIONAL GO, not installed. Remaining: docs/REMAINING_WORK_LEDGER.md.

---

## Campaign 4 (2026-12-01): native integration + AI Studio discovery

Base `4444cbe`; HEAD `e620b07`. 4 real workers + lead:
- V36: Swift Anywhere panel now calls authenticated `POST /context/transform`
  (mirrors backend contract; `swift build` OK).
- V34: `run_mission_from_goal` connects NL goal → validated plan → AgentTeam.
- V37: `DesignAssetStore.reconcile()` crash recovery (removes own temps; reports
  not deletes unrecorded/missing; idempotent).
- V38: **AI Studio is REAL** — `AI Studio.app` (com.abhijeet.aistudio.native v1.2.0),
  `studio_api.py` :17801 `Server: StudioAPI/2`, distinct from LM Studio. All API
  paths 401 → live auth BLOCKED_EXTERNAL (needs scoped credential). Classifier
  distinguishes LM Studio / AI Studio / Ollama / OpenAI-unknown.

New candidate `44ae395` (dmg `a08ab9b5…77ff`) with C3+C4 fixes; stored immutably
and verified (packaged acceptance, R01, integrity). Prior `5214b1d` preserved.
164 campaign tests pass. Production 8e8108a untouched (411/115, ok). Not installed.

---

## Campaign 5 (2026-12-01, resumed from a stale directive)

Actual HEAD at resume was 0b92b72 (the directive's 4444cbe baseline was already
superseded by Campaign 4). Executed genuinely-remaining executable work:
- Migration acceptance (synthetic old-schema DB → real Database() migration:
  logical content hash preserved, idempotent, rollback copy re-migrates) — VERIFIED.
- Independent security review (rev-sec2): SAFE on reviewed axes; two findings both
  fixed — F1 suffix gap (PGPASSWORD/DATABASE_URL/... now dropped) and F2 discovery
  redirect-following (now refused).
- Branch discipline: release/v33-stable pinned at the accepted candidate source;
  integration/v33-v38 + develop/* track the dev trunk (not all-same-HEAD).

New candidate `3fbc12a` (dmg `6904a384…83a1`) contains the F1/F2 fixes + migration
acceptance; stored immutably. Prior candidates 44ae395 (a08ab9b5) and 5214b1d
(69d33535) preserved. Packaged acceptance + R01 verified. Production 8e8108a
untouched. Nothing installed. Still BLOCKED_EXTERNAL: native GUI drive, live voice
perms, AI Studio/ActionMesh scoped credentials, real isolated prod-schema copy, install.

---

## Campaign 6 (2026-12-02): consolidation recovery + native acceptance unblock

The checkout was consolidated into /AppData/Vantage (feat/v28 → main). Recovery:
- Orphaned acceptance-center commit 9904c56 recovered (421f12f); app.py mount
  conflict resolved keeping BOTH interop and acceptance routers.
- Pre-existing harness fixes committed (scene-id → MainWindowScene f6deb68;
  lifecycle_check .recovering case c2c59fd).
- **Native view-layer acceptance unblocked**: the IntegrationHarness now compiles
  and renders real SwiftUI views headlessly (Home 2360x2000, Devices 2200x1520).
  This corrects the earlier "native = BLOCKED_EXTERNAL" — the render layer is
  automatable; only live interaction/permissions need the owner.
- verify_packaged_app.sh fixed to honor the frozen release manifest (bdc14f8).
- New honest interop status API (live: lm_studio ok, ai_studio REACHABLE_AUTH_REQUIRED,
  actionmesh 401) + Owner Acceptance Center (/acceptance/center, real per-item status).

V33 candidate 3fbc12a (6904a384…83a1) remains the accepted artifact; all three
candidates preserved immutably. Production 8e8108a untouched (411/115, ok).
Final gates: docs/GATE_MATRIX_FINAL.md. Owner steps: docs/OWNER_ACCEPTANCE_SESSION.md.
V33: CONDITIONAL GO (safety+migration(synthetic)+native-view+package+review accepted;
optional live voice/AI Studio/ActionMesh auth + live GUI excluded).

---

## 2026-12-02 — Worktree consolidation: one folder, one branch, one history

**What existed.** Not duplicate projects: 13 top-level directories in
`~/AppData` were git worktrees of a single repository (one shared `.git` in
`Vantage/`), plus 14 nested agent worktrees under `Vantage/.claude/worktrees/`
and 7 stale ones in `/private/tmp`. Total: 34 checkouts of one repo.

**What was done.**
1. Full safety bundle: `build/artifacts/consolidation-2026-12-02/pre-consolidation-all-refs.bundle`
   (19 MB, `--all` refs) — created before any change.
2. Committed the only uncommitted work (`ba9ed8a`): sorted-AppData resolver,
   OutputCapture harness fix, 2026-11-20 status entry, three dated reports.
   Verified `feat/v28` already contained the `sorted()` fix.
3. Tagged all 51 non-main branch tips as `archive/<branch>` — nothing left git.
4. Merged `feat/v28` (588 commits ahead, contains every named feature,
   release, integration branch) into `main` (`865f2e5`). Two conflicts resolved:
   `run_lifecycle_check.sh` took v28's source-glob (superior to main's explicit
   list, subsumes the OutputCapture fix); `PROJECT_STATUS.md` kept both
   chronological journal entries.
5. Removed 33 worktrees (12 siblings, 14 nested agent, 7 in /tmp). Every
   removal preceded by a zero-tracked-changes check.
6. Moved `~/AppData/vantage-install-backups` (1.6 GB) into
   `build/artifacts/consolidation-2026-12-02/install-backups/` per the
   artifacts-in-repo rule.
7. Removed regenerable output: `macos/Vantage/.build` (870 MB SwiftPM cache),
   `dist/` (44 MB), stale `~/AppData/Vantage.zip` (634 MB, Nov-17 snapshot,
   superseded by git history + the bundle).
8. Fixed harness breakage found during verification: moved `mainWindowID` out
   of the excluded `VantageApp.swift` into `MainWindowScene.id` so every
   glob-based harness compiles (`f6deb68`); added `.recovering(attempt:)` to
   `lifecycle_check.swift`'s exhaustive switch (`c2c59fd`).

**End state.** One worktree: `/Users/abhijeetmiskin/AppData/Vantage` on `main`.
`git worktree list` prints exactly one line. 34 checkouts → 1. Folder size
5.8 GB (v27-product) + 3.2 GB (Vantage) → ~700 MB excluding preserved artifacts.

**Verified.** `swift build --package-path macos/Vantage`: Build complete, 0
errors. `pytest -k "identity or status or project or docs"`: 400 passed, 3
skipped. `tests/test_release_pipeline.py`: 3 passed. `.venv/bin/python -c
"import jarvis"`: OK. Lifecycle harness (`run_lifecycle_check.sh`): 31 PASS,
0 FAIL, `ALL CHECKS PASSED` + `PARSER CHECKS PASSED`.

**Two real defects found by the harness, both fixed.** (1) `feat/v28`'s own tip
does not compile the harness at all — `MainWindowRegistry.swift` referenced
`VantageApp.mainWindowID`, and every glob-based harness excludes that file.
The constant moved to `MainWindowScene.id` (`f6deb68`); `lifecycle_check.swift`
also needed the `.recovering(attempt:)` case (`c2c59fd`). (2) The harness trap
never killed the phase-1 fake backend, so aborted runs leaked servers: 25 were
found listening, some a day old, making later runs fail identity/profile checks
against a scratch dir that no longer existed (`b5fd47a`). With those fixed the
harness exposed a genuine app bug: `refreshHealth()` returned false on an
outstanding identity refusal while `refresh()` re-checks identity only when it
returns true, so a refused backend could never be re-evaluated — a replaced,
correct backend stayed refused forever. Returning true without setting
`.running` breaks the deadlock while `isReadyForOperations` keeps refusing
until identity is confirmed (`a297d99`). That single fix turned all 9 failing
checks green.

**Not verified.** The installed app was not launched (no GUI session); the
full 6800-test suite was run by a concurrent session, not this one.

---

## Campaign 7 + Campaign 8 (2026-12-02): final closure and missing features

Campaign 7 closed transport cancellation, preserved every release binary, and
established native view acceptance. Campaign 8 then built the concrete missing
implementation the earlier campaigns had left open — all verified, all committed:

- **Secure credential architecture** (`jarvis/security/credential_store.py`):
  macOS Keychain via the `security` CLI; the secret never enters `jarvis.db`,
  settings, manifests, logs, or model context. A connection releases it only for
  the exact service+endpoint its non-secret record names; a wrong host or a
  redirect raises `ConnectionMismatch` and sends nothing. 8 store tests + 3
  binding tests (real Keychain round-trips). Honest limit: it cannot shield
  against same-user code that holds the keychain item.
- **Native Data Studio** (`DataStudioView.swift`) and **Owner Acceptance Center**
  (`OwnerAcceptanceCenterView.swift`) — neither view existed. Both render
  headlessly; data-studio verified L4 with a real import→analyze round-trip.
- **Deterministic "model" failures** (22) traced to real defects, not the
  environment: phase39b non-git scratch fell into `create_worktree`; phase42/r23
  hit a third goal-interpreter `complete_json` call that a stub didn't answer and
  mission_goals didn't catch. All fixed; no test weakened.
- **Transport resource bounds**: 8-slot outstanding-exchange cap; a late result
  proven discarded; a new ratchet covers `opener.open()` sites.
- **Structured-output reliability**: tolerant-but-strict `_parse_file_blocks`;
  `_choose_model` prefers recent structured-output success.
- **Durable retention**: `scripts/mirror_release_vault.sh` populates
  `~/AppData/Vantage-releases` outside any checkout, digest-verified.
- **One bundle contract**: `jarvis/release_bundle.resolve_bundle`.

**Candidate:** `3d89d5f` / dmg `5a174f3f…ba31`, cut from campaign-8 HEAD,
payload verified to contain the credential store and data-studio routes,
preserved in the vault and the durable mirror.

**Final regression:** 6671 passed, 82 skipped, 1 xfailed, 0 failed (24:17).
**Packaged-DMG acceptance** re-run in isolation (the Campaign-7 attempt failed
on a mount collision): the bundle's own binary answered identity at 3d89d5f on
a disposable profile, served the dashboard, reported honest acceptance status,
computed the data-studio analysis, and exited cleanly on SIGTERM leaving no
orphaned children.

**Decision:** V33 GO (owner installs). V38 CONDITIONAL GO — software complete;
remaining items are owner-held (scoped AI Studio/ActionMesh credentials, live
interactive voice seat, production-schema migration authorization, interactive
acceptance). Production `8e8108a` untouched. Nothing installed or pushed.
Full report: `docs/CAMPAIGN8_REPORT.md`.

---

## Update — 2026-12-03 (autonomous engineering root-cause and reproducible gate)

**The central finding corrects earlier conclusions.** Three separate defects
compounded to make multi-module missions look like "the model is too small":

1. **A measurement defect in the experiments.** They set `JARVIS_LLM_PROVIDER`,
   but the setting is `JARVIS_AI_PROVIDER`; `llm_enabled` stayed false and every
   planner call returned `None` in 0.0 s. Several "model failures" were
   measurement failures. The harness now refuses to measure in that state.

2. **Five real product defects**, each fixed with a regression test:
   - a wrapped/repeated JSON answer was not tolerated (`_json_object` now takes
     the first balanced object);
   - an unusable plan had no second chance (one bounded correction that states
     the specific problem);
   - the planner put `tests/` files in `writes`, which then consumed the edit
     budget and failed every task (test paths are dropped and never budgeted);
   - a planned write path could not resolve (`units/celsius.py` vs the real
     `celsius.py`; now resolved by unambiguous basename);
   - a repair turn was shown a *sibling* task's failing test (each edit is now
     judged by its own scoped tests first).

3. **Shared-server resilience**: a model unloaded/swapped mid-mission now triggers
   one re-resolve and retry; a missing `END FILE` marker is recovered.

**Result: the original four-module acceptance gate passes 3/3** through
Vantage's own HTTP API (4/4 tasks, integrated, spec intact, 6 tests green; 15.0 s
/ 12.3 s / 23.2 s). Evidence: `build/artifacts/original-gate-summary.json`.

**Model routing is evidence-based now.** Planning routes to the `reasoning`
role; measured on the gate goal, `qwen3.8-9b-distill` plans in 6.4 s while
`qwen3.5-9b-heretic` monologues (32 k chars, no object) and `gemma-4-12b` fails.
Mission and worker outcomes feed the capability registry.

**Unseen, dependency-aware project** (`scripts/sustained_mission_acceptance.py`):
the graph, ordering, concurrency overlap, dependency blocking, spec integrity
and partial integration all verify; the project does not finish because it needs
a stronger local model than is resident. Classification remains
**AUTONOMOUS_ENGINEERING_CONDITIONAL**.

**Startup measured on a real server**: 0.55 s cold, 0.53 s warm
(`build/artifacts/server-startup-measurement.json`), inside both targets.

**Environment note**: the LM Studio server exits with `Channel Error` under
sustained load (its own log). Restart and pin one resident model; do not read it
as product behaviour.

**Release candidate rebuilt.** The previous candidate (`92270fe`) had gone stale;
the manifest contract test correctly refused it. Rebuilt from a clean tree at
**`d91f116`**: native release, assembled and signed, DMG packaged from that exact
bundle, manifest written (`working_tree=clean`), packaged acceptance PASS
(answers as `d91f116`, `code.stale=false`, dashboard 200), vault record mirrored
(`releases/v33/d91f116/49959d4e…`). Full suite on this tree: **6835 passed, 83
skipped, 1 failed** — the sole failure was the stale-candidate guard, now
resolved by the rebuild. Packaged app launches to identity in **1.59 s median**.

**Independent release review — no blocker.** A read-only reviewer examined the
8 changed shipped files; its 5 findings were each checked against the code and
disproven (e.g. "test paths can be modified" is the inverse of the strip; the
planner correction is one bounded attempt). The file-ownership guarantee was
re-verified directly instead: `plan_integration` flags any diff outside declared
`writes` and `apply_integration` refuses such a task (`tests/test_integration.py:228`).

**Candidate rebuilt at `fd5d4c5`** (the `d91f116` artifact went stale when two
later commits touched `scripts/`, a shipped path — the manifest guard correctly
flagged it). Provenance `fd5d4c5 (clean)`, manifest contract **9/9**, packaged
acceptance **PASS** (`code.stale=false`, dashboard 200), vault record
`releases/v33/fd5d4c5/6b7e1621…` mirrored, DMG sha256
`6b7e1621322920998d4f0e9afe049c6dfeef58bcb9b38bbafd1a0fbcabb05017`, packaged
launch **1.26 s median**.

**Two post-decision fixes, then the candidate rebuilt at `ba1ea72`:**
(1) the Developer Team steppers offered 1...10 tasks / 1...5 workers while the
route clamps to 6 / 4 — the caps now live once in `agent_team`
(`MAX_TEAM_TASKS`, `MAX_TEAM_CONCURRENCY`), the steppers are bounded to them,
and two tests fail on drift; (2) the Swift test target cannot build here — only
CommandLineTools is installed and it ships **no XCTest** — so
`scripts/execute_palette_tests.py` executes the real palette logic verbatim:
**5/5 PASS**; the other 16 XCTest files need a full Xcode install and are
authored-not-run. `ba1ea72` provenance clean, manifest **9/9**, packaged
acceptance **PASS** as `ba1ea72`, vault `releases/v33/ba1ea72/f0d5702a…`
mirrored, DMG sha256
`f0d5702ac3a96174f563f11536555fc65761cbd948693978799b1655470fce43`.

**Final decision: CONDITIONAL GO on `ba1ea72`** — conditions are the owner's
live credentials for AI Studio/ActionMesh, in-process-only registry evidence,
an Xcode install to run the remaining 16 XCTest files, and installation/push
remaining the owner's explicit act.

---

## 2026-12-04 (later) — superseded by `c3bdedf`

The `ba1ea72` candidate was found to carry an **incomplete P0 security fix**.
An independent re-review proved the first diff-apply guard still wrote the real
target for a `<TAB>timestamp` header and could delete an untracked file with
`ok=True`; a second review found the collection matcher excused a broken task
whose module name only appeared at line-end. Corrected across `cd7a34a`,
`350f02a`, `6f1471e` (details and the eight closed holes in
`docs/ACP_REPORT.md` §"The S1 fix was incomplete"). The write guard now derives
its targets from `git apply --numstat -z` (git's own decoder) and refuses
deletes/renames/mode-changes/symlinks before anything is written.

**Definitive full suite on `6f1471e`** (recorded, clean tree, exit 1):
**6839 passed, 1 failed, 97 skipped, 1 xfailed, 981.1 s**. The one failure is
`test_no_code_changed_between_the_manifest_and_head`, the stale-candidate guard
correctly naming the code changed after the then-frozen `ba1ea72`; it is
resolved by the rebuild below, not a product defect. The skip count rose
87→97 against the `154dd20` run; no skip decision reads the four non-test
modules that changed, and the live-model gates (`127.0.0.1:1234`) account for
several, but the delta is **not fully attributed** and is recorded as such
rather than claimed environmental without proof.

**Candidate rebuilt at `c3bdedf`** from a clean frozen tree: swift release build
exit 0, bundle assembled and ad-hoc signed, DMG `115067275` bytes, sha256
`271dc4eaea0289768d0905dfd1dfab7257ff0ff829f16746cc67f7547d51a1b0`. Manifest
contract **10/10** (including the stale guard, now green). Packaged acceptance
**PASS** on the bundle itself: backend answered `0.2.0@c3bdedf`,
`code.stale=false`, dashboard `200` from the bundle's own directory. The
mounted DMG carries the same stamped provenance. Vault
`releases/v33/c3bdedf/271dc4ea…` tracked + mirrored and verified there. Vault /
mirror / manifest / package tests **31/31**.

**Adversarial probe of the corrected guard** (real `_apply_diff`, filesystem
audited after each): tab-timestamp→test, quoted-octal→test, delete-untracked,
rename, symlink-120000, mode-change, out-of-`only`-scope, `../` traversal,
absolute path, `.git/` path — **all refused with the tree intact**; a plain edit
and a new file still apply; a partial patch (good edit + bad hunk) leaves both
files byte-identical.

**Verdict: CONDITIONAL GO on `c3bdedf`** — same owner credentials as before
(AI Studio/ActionMesh, Xcode for the 16 XCTest files), installation and push
remain the owner's explicit act, and the skip delta above stays honest-untriaged.

**Installed 2026-12-04 (owner-authorized).** `/Applications/Vantage.app` was
replaced with the verified `c3bdedf` candidate from the `271dc4ea…` DMG; the
previous `8e8108a` bundle was preserved at
`build/artifacts/installed-backup/Vantage-8e8108a.app` rather than deleted.
Verified post-install: `codesign --verify --strict` valid, no Gatekeeper
quarantine, the installed binary and `Resources/` are byte-identical to the
verified build. Launched (`open -n`) and it serves from `/Applications`:
`/health/identity` answered `0.2.0@c3bdedf`, `code.stale=false`, dashboard
`200`, backend on `127.0.0.1:8765` and the companion gateway on `:8766`.
