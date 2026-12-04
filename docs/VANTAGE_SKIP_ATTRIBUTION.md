# Vantage skip attribution — 2026-12-04

Full suite `a4bcbee`: 6841 passed, 0 failed, 97 skipped, 1 xfailed, exit 0.
A `-rs` run enumerates 70 skip **lines** (a line may cover several tests).

Reason categories, from the actual `-rs` output:

| # lines | Cause | Classification | Action |
|---|---|---|---|
| 27 | **packaged bundle absent** — `test_phase95_release_integrity` looks only in `dist/` (the **Tk launcher**, executable `JarvisForge`); `test_native_launch_isolation_p9` / `test_phase96_release_preparation` look for a `dist/` bundle; `test_phase36_two_applications` etc. | BLOCKED by design | The shipping product is the **native** `macos/Vantage/Vantage.app` (bundle id `com.javrisforge.vantage`, executable `Vantage`), verified present and accepted. `dist/Vantage.app` is the separate Tk launcher, not built in this native pipeline. Correct skip, not a defect. |
| 19 | **live backend on :8765** — tests probe a running server and skip when none is on the port | environmental test design | Avoids clobbering the user's production backend (currently running on :8765). These tests verify live HTTP against a managed backend; they are not run against the user's live profile by the suite. |
| 4 | live model (LM Studio `:1234`) | environmental | LM Studio is **up** now; re-running `test_mission_runner_p9` / `test_multi_file_benchmark` / `test_local_coder` / `test_agent_team` with the live profile **passed** (54 passed, 1 skip) — see the live-model probe. The remaining "planner did not plan" is an isolated-`JARVIS_HOME` profile with no provider config; with the production profile the planner returns a valid plan (verified: `plan ok: True`). |
| 4 | `tkinter` absent — Tk launcher tests | environment | The Tk launcher (`com.jarvisforge.app`) is not the shipping product. Not installed in this Python build. |
| 2 | qrcode module absent | dependency | Fallback path is the tested path (see the module's own skip text). |
| 2 | hardware input fixture (`tools/input_probe`) absent | hardware | Needs the native input probe running; not available in this environment. |
| 2 | interactive desktop environment | environment | GUI/keyboard tests require an interactive session. |
| 2 | credential absent (real API key / api token) | **owner action** | Live AI Studio / provider tests. See `VANTAGE_INTEGRATION_MATRIX.md`. |
| 1 | companion gateway not running | environment | The gateway is a separate TLS service; not launched by the test profile. |
| 1 | ActionMesh external instance | **owner action** | Needs a reachable AMP/1.0 endpoint. |
| 1 | macOS microphone permission/hardware | hardware/permission | Voice tests. |
| 1 | browser automation env | environment | Playwright-driven layout tests. |
| 1 | Android SDK absent | environment | Android build tests. |
| 1 | arXiv unreachable | network | Research test's optional network path. |

## The historical 87 → 97 delta

Two independent observations:

1. The changed modules between the `154dd20` run (87 skips) and the `6f1471e` run (97 skips) are four non-test modules — `jarvis/tools/local_coder.py`, `jarvis/tools/local_agent_loop.py`, `jarvis/security/policy.py`, `jarvis/api/app.py` — none of which any skip decision reads.
2. **Direct experiment:** with LM Studio up, the live-model tests that previously skipped now **execute and pass** (54 passed, 1 skipped, exit 0), and the live planner returns a valid plan under the production profile. The reverse captures the delta: when the model server is absent (as in the `6f1471e` run), those tests skip; when present, they run.

The delta is therefore attributed to **live-model availability at run time**, not to a code change. The single remaining live skip (`test_mission_runner_p9:270`) is an isolated-`JARVIS_HOME` artifact — the test's default planner has no provider configured in a fresh profile, while the production profile plans successfully.

## Rule held

No test was weakened to obtain a pass. Skips were classified, not converted. A skip with a genuine prerequisite stays a skip.
