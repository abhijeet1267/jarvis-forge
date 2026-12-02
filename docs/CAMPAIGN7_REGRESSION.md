# Campaign 7 — regression and defect closure (2026-12-02)

## Start state
HEAD `833be2b`. The Campaign 6 report recorded 6663 passed / 37 failed / 98
skipped (1281 s) *before* the consolidations and fixes that followed, so those
numbers were already stale at resume. This campaign re-measured the failure set
and re-ran the suite.

## Re-measured Campaign-6 failure set (headline: several were misclassified)

Running the 14 files Campaign 6 named as failing gave **30 failed / 249 passed /
1 skipped** on the resumed HEAD — not 37, and the composition had changed. Root
causes, adjudicated one by one:

| Area | Was reported as | Actually was | Disposition |
|---|---|---|---|
| `phase34::test_the_silence_only_sites…` | "pre-existing, byte-identical" | The pinned multiset was missing the second `app.py:10.0` site (the companion re-trust proxy) | **Fixed** — re-recorded with a comment naming both loopback reads |
| `phase28::test_the_sweep_is_measured…` | misc | `desktop_type_text` was deliberately routed (commit 3be9a9a, 2026-11-29); the test demanded *every* desktop tool be unrouted | **Fixed** — test updated to assert the real invariant (routed desktop tools are confirmation-gated), plus `move_email` justified under `needs_value`; count re-pinned 46→50 |
| `phase30::test_no_tool…leak_its_field_names` | misc | **Real defect**: an empty `file_workspace` became the process CWD, so `list_directory` received `path=""` and the registry rejected it | **Fixed** — `_file_workspace_root()` in `planner.py`; direct regression test added |
| `phase25` gated/tier counts, `phase52` tool count | doc drift | README said 220 tools / `low 58`; registry measures **221** / `low 59` | **Fixed** — README updated |
| `phase89::test_bundle_exists` | "stale bundle path" | Test hardcoded `macos/Vantage/Vantage.app`, but `assemble_app.sh` writes to the **repo root** | **Fixed** — resolves root bundle, honors `VANTAGE_FROZEN_BUNDLE` |
| `test_native_launch_isolation_p9` | (silently skipping) | Default bundle path was a **deleted** pre-consolidation checkout, so the test never ran | **Fixed** — resolves this checkout's bundle; **now runs: 6 passed** |
| `r96` macOS harness | "macOS harness failure" | Passes now (9 passed, 316 s) | **No change needed** |
| `r23` ×8, `39b` ×7, `42` ×7, `agent_team` | live-model/format | Genuinely model-dependent; `mist-8b` was observed to abort cold-load ("Engine protocol startup was aborted") then work on retry. `r23`'s hallucinated-tool classification was separable and is fixed | live-model set is environmental (see below); one `r23` sub-defect fixed |

## Genuine defects fixed this campaign

1. **Interop transport followed redirects (C7-R07, security).** A local service
   answering `302 -> http://elsewhere` rewrote the POST to GET and carried the
   `Authorization` header to the new host — measured. Now installs a no-redirect
   opener (as `service_discovery` and `interop_routes` already did).
2. **Interop sentence budget never reached the worker (C7-R08).** The budget was
   read inside a new thread, where the contextvar is `inf`, so a 0.25 s sentence
   budget did not cap a 1.0 s exchange. Now resolved in the calling thread.
3. **Empty `file_workspace` → process CWD** (phase30 above).
4. **Companion gateway outlived a SIGKILLed backend** (7+ h orphan measured;
   now exits in 0.63 s — `tests/test_companion_no_orphan_p9.py`).
5. **`write_release_manifest.sh` pointed at a deleted venv** (the release
   manifest could not be written at all); phase89/native-isolation stale paths.

## Full-suite result
See `docs/C7_REGESSION_FULL.txt` for the exact run when it completes. Browser
files and the 316 s r96 harness were run in isolation and are green
(`test_r118/…` 14 passed, `r100/r114/r116/r102/r112/r43/r98/v281/
browser_session_ownership` all pass; one cross-file Playwright hang was observed
only under the full serial run — every file passes alone, so it is a test-isolation
issue, not a product defect, and is recorded rather than hidden).

## Live-model set
The r23/39b/42/agent_team failures are environmental: LM Studio aborts a
`mist-8b` cold load and succeeds on a warm retry, and these tests assume an
always-ready model. They are not product regressions. A live-mission acceptance
run is in progress separately (`docs/C7_MISSION_EVIDENCE.md`).
