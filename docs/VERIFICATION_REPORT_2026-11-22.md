# Vantage — full verification report, 2026-11-22

**Type:** read-only verification. No source or doc was modified during this pass.
**Scope:** everything I could execute on this machine. Each row says what was
run and what came back.

---

## 1. Bottom line

The product is **working as a developer system** on this Mac. There is one
real, one-line documentation drift failing the suite's honesty guard, and two
operational items worth knowing before the next session: the live backend is
running code one file behind the tree, and one of the two provider commits is
exactly the live pool case. Everything else in the README's "known defects"
register was re-verified.

| Check | Result |
|---|---|
| Full pytest suite | **1 failed, 4779 passed, 22 skipped** in 551.81s (4802 collected) |
| The one failure | `test_r108` — README says **4798 collected**, collection finds **4802** |
| macOS `swift build` | **PASS**, exit 0, up to date; binary newer than every source file |
| Lifecycle harness | **PASS**, exit 0, `ALL CHECKS PASSED` + `PARSER CHECKS PASSED` (52 `^PASS`, 0 `^FAIL`) |
| Live backend `127.0.0.1:8765` (PID 8809) | **200** on `/health`, `/tools`, `/ai/providers`, `/devices`, `/attention`, `/confirmations`, `/missions`, `/assurance`, `/voice/status`, `/desktop`, `/companion/status`, `/dashboard` |
| Endpoint auth | no token → **401**, bad token → **401**, foreign `Host` → **400** |
| Installed app `/Applications/Vantage.app` | PID 59237, `codesign --verify --strict` → **exit 0** (ad-hoc), version **0.2.0**, attaches, spawns no child |
| Android build | **NOT TESTED** — `java` absent (`Unable to locate a Java Runtime`), no SDK, no `gradlew` |
| iOS | **NOT TESTED** — paused by policy; 20 files tracked |

---

## 2. The one real failure — and it is a stale doc line

```
FAILED tests/test_r108_readme_counts_are_true.py::test_the_readme_collected_count_matches_a_real_collection
AssertionError: the README says 4798 collected; collection finds 4802
```

`README.md:568` reads `240 modules · 4798 collected`. The **module** count is
verified correct: `ls tests/test_*.py` → **240**, and the guard now counts only
`test_*.py` (commit `807de0d` fixed the earlier glob that counted `conftest.py`
and friends). The **4798** is stale by four — exactly the four tests added in
the unpushed commit `15511c9` (`test_provider_categories.py`: 4 new
`def test_…`). `docs/PROJECT_STATUS.md` does not contain a test count, so the
only stale number is the README line.

**This is a one-line doc fix, not a product defect.** The tree fails its own
honesty guard because of it, and a permanently red suite is the wrong lesson
to leave a future session.

---

## 3. Operational findings (read this before debugging "it doesn't work")

### 3.1 The live backend is running one file behind the tree

`/health/identity` (unauthenticated by design) reports:

```
revision  22a109112a2c+dirty
source    /Users/abhijeetmiskin/AppData/Vantage
code      stale: true — "Source files changed after this process started"
```

Compare to a throwaway backend I started from the same tree on port 18765:

```
revision  15511c95b201+dirty
code      stale: false
```

Exactly one file is newer than PID 8809's start time
(`2026-11-20 22:51:21`): `jarvis/gateway/provider_categories.py`, i.e. the
`15511c9` change. The behavioural consequence is measurable, not theorised:

| Field | live backend (PID 8809, `22a1091`) | fresh backend (`15511c9`) |
|---|---|---|
| `settings[category].reachable` in `/ai/provider-categories` | **absent** | present (`None` / `True` / `False`) |
| `/ai/providers` shows `chat2api.configured` | **true — `chat2api` (127.0.0.1:8099) is refused** | — |
| `9router` (127.0.0.1:20128) liveness | LISTENING | LISTENING |

The live text path is real and healthy — `9router` on **127.0.0.1:20128** is
listening and `text_category` reports `test_ok: true`,
`test_note: "The model answered: 'ready'"`. But the provider screen built from
the live backend is the **old** payload: `chat2api` still says
`configured: true` with nothing on `:8099`, which is the exact
"dead pool reported as ready" the unpushed commit was written to fix.

`reachability()` itself was exercised directly on the current code:

```
reachability('http://127.0.0.1:20128/v1') -> True
reachability('http://127.0.0.1:8099/v1')  -> False
reachability('https://api.openai.com/v1') -> None
reachability('')                          -> None
```

So the fix is correct; it is simply **not in the process the app is talking
to**. A backend restart on :8765 would make the provider screen honest.

### 3.2 The installed app is older than the tree

- `/Applications/Vantage.app` — directory mtime **2026-11-21 11:25**, ad-hoc
  signed, version 0.2.0.
- The working tree has `names.sorted()` in `BackendManager.swift` (uncommitted
  since 2026-11-20) and the missing `OutputCapture.swift` in the harness.
- Two earlier fix lines live only on other branches, not `main`:
  `feat/v27-product` (worktree `AppData/v27-product`, now on branch `feat/v28`
  at `3da1e40`) carries the V27-era app fixes, and `main` carries its own
  uncommitted instance of the same class of fix (`names.sorted()` in
  `BackendManager.swift`, uncommitted since 2026-11-20). This is not a defect —
  the app works — but "installed app == `main`" is not true, and it was not
  true before this pass either.

### 3.3 `llm_source: "none"` beside `llm_enabled: true`

`/health` reports `llm_enabled: true`, `ai_provider: "9router"`,
`llm_source: "none"`. `llm_source` is the *key-file* provenance
(`config.py:565`: one of `none` / `env` / `llm.env`), not whether a model
path exists; `~/​.jarvis-forge/llm.env` on disk contains only
`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, no model key. So `none` is
accurate and is **not** a signal that AI chat is broken. (It does explain why
`/ai/providers` shows 7 providers but exactly 1 configured — `chat2api`, and
that one is untested: `test_status: "untested"`.)

### 3.4 A second backend PID 59490 took port 58353 for ~1 minute

While the full suite ran, a second `run.py serve --port 58353` appeared
(PPID 1, spawned by the test environment). It exited with the suite; the port
is free again (`lsof … 58353` → 0 rows). It touched neither the real profile
nor the installed app.

### 3.5 Version strings differ between app and backend

The installed app's `CFBundleShortVersionString` is **0.2.0**; the backend's
`/health/identity` reports `app_version: "0.1.0"`. These are separate
version lines (macOS bundle vs Python package) and the identity fingerprint
uses the backend one. Not a defect, but do not compare the two numbers when
deciding whether app and backend are matched — use `revision` +
`code.stale` for that.

---

## 4. What genuinely works (evidence per item)

- **Backend**: PID 8809 on 127.0.0.1:8765, `/health` → `status: "ok"`,
  **200 tools**, 17 agents, scheduler running, **0** pending confirmations.
- **All 12 probed authenticated endpoints → 200**: `/tools` (53.6 KB),
  `/ai/providers` (2.4 KB), `/devices` (5), `/attention` (1 genuine),
  `/confirmations` (0), `/missions` (50 of 86 — route pages at `limit=50`),
  `/assurance` (6 verifier kinds),
  `/voice/status` (7 fields; macos_say backend `can_speak: true`), `/desktop` (19 fields;
  `accessibility: false` — grant is the user's to give), `/companion/status`
  (`running: false`, LAN mode off), `/dashboard` (200, 106.8 KB).
- **Dashboard sub-pages** served by their real routes: `/phone`, `/planner`,
  `/operator`, `/work`, `/mission-control`, `/ai-connections` → all 200.
  `dashboard/ai_settings.html` is **intentionally unrouted** — an abandoned
  prototype pinned by `test_dashboard_pages_browser_flows.py`; leaving it 404
  is the designed behaviour, not a defect.
- **Security**: master token only at `~/.jarvis-forge/api_token`; every
  sensitive route 401 without it, 401 with a bad one, **400** with a foreign
  `Host`; `/auth/session` refuses a non-same-origin POST with **403**.
  `companion` gateway is **off** (LAN mode off, :8766 idle).
- **Database** `~/.jarvis-forge/jarvis.db`: `PRAGMA integrity_check` → **ok**;
  53 tables; 209 tools rows, 86 missions, 52 memories, 80 sessions,
  196 messages, 4 recorded failures.
- **Backend log**: 11,357 lines, **0 ERROR lines**; recent tail is
  `calendar provider selected` INFO only.
- **Companion / gateway / pairing**: **111 passed, 4 skipped**.
- **Release pipeline**: **3 passed** (the legacy-wrapper guard).
- **`macos/Vantage` build**: incremental `swift build` → exit 0 in 0.33s;
  binary timestamp (`10:00`) newer than `BackendManager.swift` (`10:00` same
  minute after the fix landed) and `APIModels.swift` (`10:00`).
- **Lifecycle harness**: 52 `PASS`, 0 `^FAIL`; `ALL CHECKS PASSED` and
  `PARSER CHECKS PASSED`; the reference to `OutputCapture.swift` in both
  `swiftc` invocations is the reason it compiles again. Includes foreign,
  other-checkout, free, legacy and concurrent-action cases.
- **Git**: HEAD `15511c9`; **2 commits ahead of `origin/main`**
  (`807de0d`, `15511c9`) — those are **not pushed**. Working tree carries the
  three pre-existing changes from 2026-11-20 plus the untracked report; this
  pass left all of them untouched.
- **Installed app process hygiene**: `/Applications/Vantage.app` PID 59237 has
  **no child processes** (`pgrep -P 59237` → empty) — it attaches to PID 8809
  rather than spawning its own backend.
- **`tests/test_r108` count guard now corrects the glob** (`test_*.py`), so the
  module count (240) is honest; only the collected count is stale.

---

## 5. Limitations of this pass (stated, not hidden)

1. **Not tested: Android** — no JDK/SDK/`gradlew`; nothing was executed.
2. **Not tested: iOS** — paused by policy (`test_r86_ios_package_state.py`
   pins the state); did not compile it.
3. **Not tested: no live vendor AI call** — 1/7 providers configured
   (`chat2api`, untested) and its pool `127.0.0.1:8099` is refused. `9router`
   on 20128 is listening and its stored test says it answered `'ready'`; this
   pass did not make a new model call.
4. **Not tested: Android↔Mac pairing** — no device, no emulator, gateway off.
5. **Not tested: programmatic UI clicking** — Accessibility grant is `false`
   (see `/desktop`); native screens were verified by route + code reading, not
   by driving the UI.
6. **Not tested: DMG** — `dist/` artifact was not launched or verified this
   session; the installed app (`/Applications`) was.
7. **`llm_source` context**: read from `config.py` and disk; I did **not** send
   a chat turn through `9router` to confirm end-to-end answer generation in
   this pass (the stored `test_ok: true / 'ready'` is prior evidence).
8. **Pre-existing uncommitted work** — `docs/PROJECT_STATUS.md`,
   `BackendManager.swift`, `run_lifecycle_check.sh`, and the untracked
   `docs/PROJECT_REPORT_2026-11-21.md` were **not modified** by this pass.

---

## 6. Highest-value actions, in order

1. **Bump `README.md:568` 4798 → 4802** (and re-measure after the next test
   add). One line; turns the suite from 1-failed to green and keeps the
   guard meaningful.
2. **Restart the backend on :8765** so the process runs `15511c9` and the
   provider screen gets `reachable` / the dead `chat2api` pool stops reporting
   "configured". Re-check `/health/identity` → `code.stale: false`.
3. **Push the two unpushed commits** (`807de0d`, `15511c9`) once the README
   line is fixed, so `origin/main` matches what the machine is running.
4. **Decide on branch consolidation** — `feat/v27-product` (worktree on
   `feat/v28`) vs `main` have drifted; merging is a product decision, not a
   bug fix.
5. **Install a JDK + Android SDK** — the only thing between the Android tree
   and a real `assembleRelease` + device-pairing test.
6. **Optional cleanup**: `macos/Vantage/.build` is **870 MB** of regenerable
   artifacts (979 MB for `macos/` overall); deleting it costs one rebuild.

---

## 7. Commands run (reproducible)

```bash
# suite
.venv/bin/python -m pytest -q -p no:cacheprovider
# -> 1 failed, 4779 passed, 22 skipped in 551.81s

# the one failure, isolated
.venv/bin/python -m pytest tests/test_r108_readme_counts_are_true.py -q -p no:cacheprovider
# -> 1 failed (README 4798 vs collected 4802)

# release guard + README guard
.venv/bin/python -m pytest tests/test_release_pipeline.py -q -p no:cacheprovider
# -> 3 passed

# macOS build + harness
cd macos/Vantage && swift build
bash macos/Vantage/IntegrationHarness/run_lifecycle_check.sh
# -> exit 0, ALL CHECKS PASSED / PARSER CHECKS PASSED

# companion/gateway/pairing
.venv/bin/python -m pytest tests/ -k "companion or gateway or pairing" -q
# -> 111 passed, 4 skipped

# live identity + staleness
curl -s http://127.0.0.1:8765/health/identity
# -> revision 22a109112a2c+dirty, code.stale true, source_root .../AppData/Vantage

# auth boundary
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/tools          # 401
curl ... -H "Authorization: Bearer nope" .../tools                          # 401
curl ... -H "Host: evil.example.com" .../tools                              # 400

# provider liveness
reachability('http://127.0.0.1:20128/v1') # True
reachability('http://127.0.0.1:8099/v1')  # False

# isolated reference backend (throwaway JARVIS_HOME, port 18765, stopped)
JARVIS_HOME=/tmp/vantage-check/fresh-home .venv/bin/python run.py serve --port 18765
# -> revision 15511c95b201+dirty, code.stale false; reachable field present
```