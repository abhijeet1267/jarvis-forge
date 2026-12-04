# Vantage full-functionality audit — 2026-12-04

What was checked, what was found, what was fixed and what remains. Every claim
below was produced by running code, reading source, or a dispatched worker whose
evidence is reproducible. Classifications: **PASS**, **FAIL**, **BLOCKED**,
**SKIPPED**, **NOT TESTED**.

Source tree under test: this checkout, `main`, start commit `4bf4d21`, ending at
the commit that carries this document. Nothing was merged from another tree.

## What "working" means here

Not "pytest is green". A feature counts only when a person can reach it in the
packaged app and it does the thing it claims, with real execution behind it.
Every finding below was confirmed against source and, where runnable, run:

- 221 tools in the registry, every one with a callable handler (no "no handler"
  registrations). 30 handlers were executed: 24 succeeded, 6 failed with honest
  errors because the service they need is not present.
- 17 agents dispatch real handlers through one gate
  (`Agent.execute` → Control Tower → policy → handler). No agent returns a canned
  report.
- 95 native client routes were checked against the backend's 354 routes: zero
  live mismatches.
- 59 native navigation cases all reach a destination.

## Defects found and fixed this campaign

Each has a regression test that fails without the fix (except the two native-UI
ones, which are pinned by the release build plus source review, since there is no
GUI test harness on this machine).

| # | Severity | Defect | Fix | Commit |
|---|---|---|---|---|
| 1 | P0 | A diff could write outside the file it was validated for: a tab-timestamp header, a delete of an untracked file, a rename, a mode change, or a `120000` symlink all passed the old textual parse. | `_apply_diff` validates every target with `git apply --numstat -z` (git's own decoder) and refuses anything but `create mode 100644/100755`. 12 attack vectors refused, tree intact. | `cd7a34a`, `350f02a`, `6f1471e` |
| 2 | P0 | Cancelling a job did not stop the rest of its plan: the action loop never re-read the job. | The loop re-reads the job each step and stops, marking the rest SKIPPED. | `d8cfd34` |
| 3 | P1 | A team plan approved for one project could run and auto-merge into another: the stored plan did not name its directory. | The plan stores its `path`; a resume naming a different path is refused 409. | `b62fea3` |
| 4 | P0 (first run) | A keyless loopback model (LM Studio) was uncallable: a fresh profile fell silently to the offline planner unless a fake key was typed. | A user-supplied loopback endpoint is callable without a key; 9Router keeps requiring its key. | `d65c632` |
| 5 | P0 (false negative) | A working provider showed "Not configured": the card and Test read only the Keychain, not `llm.env`. | Both read the effective key. | `d65c632` |
| 6 | P1 | The dashboard offered five providers with no adapter; every "Add" 404'd. | The dropdown is built from `GET /ai/providers`. | `d65c632` |
| 7 | P1 | `read_email` (declared READ) set `\Seen` — reading a message mutated the mailbox. | Fetches `BODY.PEEK[]`. | `8ba0cd4` |
| 8 | P1 | "restore from trash X" routed to `delete_file`; "run home routine goodnight" became a shell command named `home`. | The delete rule defers on restore verbs; the home rule claims the named routine. | `84070da` |
| 9 | P1 | A held or refused browser close cleared the page and claimed success; a failed flow save was announced as saved. | Both check the real outcome. | `84070da` |
| 10 | P1 | A cancelled/timed-out team run leaked every worktree and branch it made. | Cleanup runs on the cancellation path too, never discarding unmerged commits. | `57c65e1` |
| 11 | P1 | A consequential n8n workflow ran with no approval of its own — the handler passed its static risk level as the adapter's `confirmed` flag. | The handler looks up an approved record naming this exact tool. | `5a31d9c` |
| 12 | P2 | Testing an ActionMesh connection probed AI Studio. | The test route branches on the stored service. | `d65c632` |
| 13 | P2 | A duplicate `reschedule_unfinished` registration silently overrode the first. | Removed. | `84070da` |
| 14 | P1 | `ProvidersView.swift` (598 lines) was referenced nowhere; two screens shared the title "AI Providers". | Removed; the build is clean without it. | `9bbfa3a` |
| 15 | P2 | `dashboard/ai_settings.html` called a route that never existed; every call 404'd. | Deleted. | `ad8f359` |
| 16 | P3 | `get_location_summary` returned `ok=True` with `verification=FAILED` and a message that could read as success. | Set `verification=FAILED` deliberately (the handler did complete — the same shape the car/home readings use) and the message says "is not available". An attempt to reword it to "could not read" was reverted because it broke the wording a Phase-15 acceptance test pins; the doc briefly claimed the reword had landed. | `a0ad58d` |
| 17 | P0 | The companion gateway checked `PHONE_ALLOWED` against the raw path and forwarded that same string; httpx canonicalised `..` on the way out, so `/missions/../openapi.json` reached the backend as `/openapi.json` carrying the master token — any route, from a paired phone. | A path with a dot segment, encoded dot/slash, backslash, NUL or doubled slash is refused before the check; the checked and forwarded path are the same string. Real-socket repro now 403, backend saw nothing. | `e4ba733` |

## Verified working (PASS)

| Area | Evidence |
|---|---|
| Command pipeline and approvals | A real file was deleted through the full approve path: stage 1 returned CONFIRM with an id; stage 2 returned `Moved … to Trash.` and the file was gone. |
| Permission re-check before execution | `pre_execute_check` re-runs parameter validity, device, path/home guard and revocation; an approval that is no longer allowed is refused with "I did nothing". |
| Local model inference and planning | Real completion from `127.0.0.1:1234`; `plan_from_goal` produced a valid 3-task DAG under the production profile; a live worker fixed a real bug in 9.92 s. |
| Coding agent | Real git worktree, real edits, real test run; verified in `tests/test_v287_provider_inference.py`. |
| Developer Team | A live run produced a real DAG, real worktrees and real merges; 24 team tests pass. |
| Missions | Per-step policy re-evaluation; evidence ids per condition. |
| Email | Real IMAP/SMTP and Maildir; reads no longer mutate the mailbox. |
| Files | Reversible trash; path/home guards; diff-apply safety policy. |
| Native app | `swift build -c release` clean; 59/59 navigation cases reachable; 95/95 client routes resolve. |
| Dashboard | Served and reachable; the provider list is now the server's own. |

## Blocked on the owner (BLOCKED)

| Area | What is missing | Verify |
|---|---|---|
| AI Studio | A scoped token — the service is live at `127.0.0.1:17801` and answers `401` to `/vantage/v1/discover`. | `curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:17801/vantage/v1/discover` → 200 |
| ActionMesh | A running instance (nothing on `:57121`/`:49429`). | `GET /interop/status` → `REACHABLE` |
| Apple notarization | No signing identity on this machine (0 identities, `spctl` rejects the ad-hoc build). | `security find-identity -v -p codesigning` |
| Android build | No JDK and no Android SDK on this machine. | `cd android && ./gradlew assembleRelease` |

None of these is something the code can supply. Each is recorded with an exact
owner action in `VANTAGE_INTEGRATION_MATRIX.md` and the release report.

## Not tested, and why (NOT TESTED / SKIPPED)

- **GUI interaction of the native app.** A production instance is running and
  must not be disturbed; every native finding is a code-path defect provable from
  source. The two P1 UI fixes are pinned by a clean release build.
- **97 tests skip.** Every one is attributed in `VANTAGE_SKIP_ATTRIBUTION.md`;
  none is an unexplained skip.
- **Long voice/hardware paths** (microphone permission, physical devices) —
  honest skips with a stated prerequisite.

## Deliberate non-defects (so a future session does not re-report them)

- `get_location_summary`, `click_desktop`, `type_desktop_text`: honest stubs or
  deliberately-unrouted actuations, documented in the feature registry.
- Health labels are built from evidence, never constants; a stale "Verified"
  badge is cleared when the tested config changes.
- Interop status never over-claims (`authenticated:false` always).

## Where the remaining risk is

The largest unresolved items are not "does the tool work" but "does the boundary
hold", and they are security-shaped:

1. A cancelled team run now cleans up, but the same class — a background task
   whose bookkeeping is skipped on an exceptional path — should be swept for
   again, not assumed closed.
2. The n8n approval fix relies on the permission engine's record naming the tool;
   any *other* tool that takes a boolean "confirmed" from its own callers should
   be audited the same way. The audit found this pattern in one place; that is not
   a proof it exists only there.
3. The packaged binary must contain exactly this verified implementation. That is
   proven only by rebuilding from the final commit and re-running the packaged
   acceptance (see the release report) — a DMG built from an earlier commit is
   not this code.
