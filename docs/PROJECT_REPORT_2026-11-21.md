# VANTAGE / JARVIS Forge — full project report

**Measured:** 2026-11-21 11:50 IST · **HEAD:** `22a1091` on `main` ·
`origin/main` == `HEAD` (0 ahead, 0 behind)

Every number below was produced by a command run against this tree in this
session. Where something was not run, it says so.

---

## 1. What the project is

A permissioned, multi-agent personal AI operating system.

| Component | Path | State |
|---|---|---|
| Backend (FastAPI) | `jarvis/` — 251 Python files, ~85.8k lines | running, 200 tools |
| macOS app (SwiftUI, SwiftPM, zero deps) | `macos/Vantage/` — 150 Swift files | builds clean, installed |
| Android companion (Kotlin/Compose) | `android/` — 50 Kotlin files | tracked in git; **cannot be built here** |
| Dashboard (served) | `dashboard/` — 9 HTML pages | serving `200` |
| Legacy WebView wrapper | `installers/android/` | DEPRECATED, correctly out of the release path |
| iOS | `ios/` — 20 tracked files | paused by policy, does not compile |

---

## 2. Measured health

### Tests — the headline number

```
.venv/bin/python -m pytest -q -p no:cacheprovider
-> 2 failed, 4774 passed, 22 skipped  in 605.28s
```

**4798 collected.** Both failures are one real defect (below), not flakiness.
No test was weakened or skipped to reach this number.

### Builds and harnesses

| Check | Result |
|---|---|
| `cd macos/Vantage && swift build` | **PASS**, exit 0, 0 errors, 0 warnings |
| `IntegrationHarness/run_lifecycle_check.sh` | **PASS**, exit 0, all checks + parser checks |
| `tests/test_release_pipeline.py` | **PASS**, 3 passed |
| Android `assembleRelease` | **NOT TESTED** — no JDK, no Android SDK on this machine |

### Live services

| Service | State |
|---|---|
| Backend | PID **8809**, `127.0.0.1:8765`, revision `22a109112a2c+dirty`, `code.stale: false` |
| Companion gateway | **not running** — LAN mode off, port 8766 idle |
| Dashboard | `GET /dashboard` → **200** |
| Installed app | `/Applications/Vantage.app` PID 59237, attached, no children |

Authenticated endpoint probes against the live backend:

| Endpoint | Status | Items |
|---|---|---|
| `/health` | 200 | status `ok`, scheduler running, 30s tick |
| `/tools` | 200 | **200 tools** |
| `/ai/providers` | 200 | 7 providers, **1 configured** (`chat2api`) |
| `/devices` | 200 | 5 |
| `/attention` | 200 | 1 genuine item |
| `/confirmations` | 200 | 0 pending |
| `/missions` | 200 | 1 |
| `/assurance` | 200 | 2 |
| `/voice/status` | 200 | 7 fields |
| `/desktop` | 200 | 19 fields |
| `/companion/status` | 200 | `running: false` (LAN off) |

---

## 3. The one real test failure, diagnosed

`tests/test_r108_readme_counts_are_true.py` — 2 tests, one cause: **README is
stale**, the guard is correct and is doing its job.

| Claim | README (line 568) | Reality |
|---|---|---|
| test modules | 240 | **243** `.py` files in `tests/` |
| collected | 4631 | **4798** |

The module discrepancy is a **wrong glob in the guard**, not wrong prose: the
test counts `tests/*.py` (243, includes `conftest.py`, `envcaps.py`,
`isolated_server.py`) while the README's word "modules" plainly means
`test_*.py` (exactly **240**). The README's module number is right; the test's
denominator is too broad.

The collected discrepancy is genuinely stale: **167 tests were added** after
`1bb09ab "Bring the published counts to the frozen tree"` (2026-11-18).

Neither is a product defect. Both are doc-drift, and the tree currently fails
its own honesty check because of it.

---

## 4. CLAUDE.md is out of date — four concrete errors

CLAUDE.md is the resume protocol every session trusts. Four of its assertions
are now false:

| Claim in CLAUDE.md | Measured now |
|---|---|
| "`android/` … **Currently untracked by git** — `git ls-files android/` returns 0 files" | **64 files tracked** since `32f7371` (2026-11-14). `git status android/` is clean. |
| "Repo is ahead of origin by ~69 commits" | **0 ahead, 0 behind.** It was pushed. |
| "`swift build -C macos/Vantage`" | `-C` is not a valid option. Correct: `cd macos/Vantage && swift build`. |
| "tests/ pytest suite (~2714 tests)" | **4798 collected**, 4774 passing. |
| "Update `.autodev/tasks.json`" / "current checkpoint is `VANTAGE_AUTODEV_STATE.md`" | That file **does not exist**; `PROJECT_STATUS.md` points at it anyway. |

`docs/PROJECT_ROADMAP.md` repeats the untracked-android claim in R0.3 and adds
numbers that are now wrong ("1,380 untracked files", "71 commits ahead", "92
unit tests"). R0.3's premise is gone: nothing needs the owner's `git add`.

The defect register's substance is otherwise accurate — the release pipeline
really does invoke `android/build_apk.sh`, the legacy wrapper really is marked
DEPRECATED, and `test_release_pipeline.py` really does enforce both.

---

## 5. What actually works, end to end

- **The installed app is current and live.** `/Applications/Vantage.app`
  (25 MB, `com.jarvisforge.vantage` 0.2.0, ad-hoc signed, `codesign --verify
  --strict` valid) attaches to the running backend and renders real data — 200
  tools, Provider 9router, 5 devices, 1 genuine attention item. It spawns
  nothing (`pgrep -P` empty) and left PID 8809 untouched.
- **Crash recovery works.** Kill the backend → the footer offers *Start
  Backend* → pressing it starts one → the button disappears once it answers.
  Proven in a disposable profile. Three separate defects had to be fixed for
  this to be true (a stale lifecycle verdict, `resolvePython` falling through
  to a Python without fastapi, and `spawn_command` hardcoding `.venv/bin/python`
  that a bundle does not have).
- **Cold launch works.** Home used to show "could not read attention, devices,
  pending approvals" beside a green *Running* pill because `.task` fired once
  and never reloaded. It now reloads when the connection becomes usable.
- **The security model is intact.** Master token only on the Mac;
  `/health`, `/tools`, `/devices` and every other sensitive route return **401**
  without it (verified). Gateway is off in LAN mode, so nothing is exposed.
- **Companion gateway, Android pinning, release pipeline** are all test-covered
  (31 gateway tests, 3 pipeline tests, cross-language pinning proof).

---

## 6. What does not work, or was never verified

Stated plainly, ranked by consequence:

1. **Android cannot be built or run here.** `java` is absent entirely (not even
   `java_home` resolves), and there is no Android SDK at
   `~/Library/Android/sdk`. The 50 Kotlin files are tracked and its unit tests
   were measured passing in October with JDK 17 — but nothing was executed
   this session. No emulator or phone exists, so **device-level pairing has
   never been tested**.
2. **iOS does not compile** — 23 errors recorded 2026-10-22. Paused by policy;
   `tests/test_r86_ios_package_state.py` pins the state so it cannot drift
   silently. Not a regression, but it is dead code in the tree.
3. **No AI conversation has ever run against a real provider on this machine.**
   1 of 7 providers is configured (`chat2api`); the rest have no key.
   `PROVIDER_LIVE_VENDOR_CALL: NOT MEASURED` — no vendor has been contacted.
4. **The native UI has never been driven programmatically.** Navigation to
   four of six screens was verified by reading wiring and probing routes, not
   by clicking. The Accessibility grant that would allow clicking is the
   user's to give and the campaign forbids changing it.
5. **The DMG is not notarized** (no Developer ID credentials) and Gatekeeper
   rejects it. `dist/Vantage-0.2.0.dmg` (43.3 MB, Nov 18) is **older than main**
   and has a staged backend that makes it self-rooted — it is not the artifact
   now installed.
6. **`macos/Vantage/.build` is 870 MB** of build artifacts in the working tree;
   `macos/` totals 979 MB. Not a defect, but it dominates disk use and is
   regenerable.

---

## 7. Open work

`.autodev/tasks.json`: **96 completed, 4 blocked, 1 pending** (101 total).
`scripts/autodev/autodev status` → "No run on record."

| Task | Status | Blocker |
|---|---|---|
| E12 release readiness | pending | Gatekeeper rejects ad-hoc; no install/uninstall docs; DMG not tied to a commit |
| Email organize | blocked | owner decision on real IMAP operations |
| Capability registry gate | blocked | owner decision: wire as a request gate or delete |
| Android companion | blocked | no JDK, no SDK, no device |
| V15 desktop automation T1–T10 | blocked | Accessibility grant only the user can give |

Genuinely agent-doable and unblocked: the README count drift, the
`test_r108` glob, the CLAUDE.md corrections, and E12's documentation half.

---

## 8. Separate worktrees on disk

15 worktrees are registered; 3 are `prunable` (`/private/tmp/*`, detached).

| Worktree | Branch | HEAD |
|---|---|---|
| `/Users/abhijeetmiskin/AppData/Vantage` | `main` | `22a1091` |
| `AppData/v27-product` | `feat/v27-product` | `e39e804` (current app fixes) |
| `AppData/v26-integrated` | `fix/v26-integrated-identity` | `91900e1` |
| `AppData/Vantage-v26` | `feature/v26-voice-operator-actionmesh` | `a7d4226` |
| `AppData/Vantage-voice-operator` | `feature/voice-operator-actionmesh` | `e29d3cd` |
| `AppData/v26-w-{action,idem,native}` | `w/v26-*` | `f94bb79` / `87c9d76` / `7070967` |
| `AppData/w-{events,mission,native2,r105,receipt}` | `w/*` | 5 branches |

The three V27-era fixes (cold launch, recovery verdict, correct interpreter)
and the staging-free install currently live **only on
`feat/v27-product` at `e39e804`** — they are not on `main`. `main` carries a
separate, uncommitted instance of the same class of fix (the identity-resolver
sorting, plus the harness `swiftc` fix) that has sat uncommitted since
2026-11-20.

---

## 9. Uncommitted work on `main` (not mine)

```
 M docs/PROJECT_STATUS.md                              (+54)
 M macos/Vantage/IntegrationHarness/run_lifecycle_check.sh  (+2)
 M macos/Vantage/Sources/Services/BackendManager.swift  (+9/-1)
```

The BackendManager change is the `names.sorted()` identity fix; the harness
change adds the missing `OutputCapture.swift` to both `swiftc` invocations.
Both are correct and both are exercised by the passing harness above. They
have been left in place, untouched, as the working rules require.

---

## 10. Quality assessment

| Dimension | Score | Basis |
|---|---|---|
| Functional correctness | **7.5** | 4774/4798 pass; the 2 failures are a doc guard, not behaviour |
| Test reliability | **8.5** | 10-minute deterministic offline run; every skip names a prerequisite |
| Security / privacy | **8** | Token auth enforced on every sensitive route (401 verified); pinning implemented and pinned by tests; gateway off by default |
| macOS app | **7.5** | Builds clean, attaches to the live backend, recovery proven; UI never driven programmatically |
| Android | **4** | Source is real and test-covered historically, but nothing builds or runs here; device pairing never tested |
| Documentation | **5.5** | Extensive (37 docs) but demonstrably stale in the four places a session relies on most |
| End-to-end completeness | **6.5** | The Mac experience is real; no AI conversation has ever run; no phone has ever paired |
| Release readiness | **5** | Ad-hoc signed, Gatekeeper-rejecting, not notarised, DMG older than `main` |

**Overall: working developer product with a genuine macOS client, not a
shippable release.** The gap between those two is packaging and verification
breadth, not missing engineering.

---

## 11. The highest-value next actions

1. **Correct CLAUDE.md and R0.3** — a resume protocol that misstates git state
   and ships a broken build command costs every future session time.
2. **Fix the README counts and the `test_r108` glob** — turns the suite from
   2-failed to green, which matters because a permanently red suite trains
   people to ignore it.
3. **Merge `feat/v27-product` (`e39e804`) into `main`** — the app in
   `/Applications` is built from work that is not on `main`.
4. **Install a JDK and the Android SDK** — the only thing between the Android
   tree and a real build.
5. **E12's documentation half** — install/uninstall docs and a build manifest,
   which need no user action and unblock the release task's agent-doable part.