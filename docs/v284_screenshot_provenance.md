# V28.4 — Provenance of `~/Desktop/jarvis_1795348571.png`

Investigator: Agent 07 (P1). Date of investigation: 2026-11-22. Worktree:
`/Users/abhijeetmiskin/AppData/v27-product` (branch `feat/v28`). All methods
below were read-only: no Desktop file was opened, moved, renamed, or had its
pixels read; the candidate backend was never driven to take a real screenshot.

## The question

At ~17:26 local on 2026-11-22 a file appeared at `~/Desktop/jarvis_1795348571.png`
(1.2 MB), taking the Desktop `jarvis_*.png` count from 77 to 78. The V28.3
candidate's screenshot tool demonstrably writes into its profile
(`<JARVIS_HOME>/artifacts/`). Did something else create it, or did a process using
the OLD code create it — and can the source be named?

## Evidence

### 1. Filesystem metadata (stat / mdls / xattr) — PASS

Command: `stat -x` and `stat -f '...' ~/Desktop/jarvis_1795348571.png`

```
Size: 1273787     FileType: Regular File
Uid: 501  Gid: 20  Mode: 0644
Birth:  Sun Nov 22 17:26:11 2026
Modify: Sun Nov 22 17:26:11 2026
Change: Sun Nov 22 17:26:11 2026
flags: -            (no uchg/immutable)
```

Birth, modify and change are identical to the second — a single creation event,
not a file moved or copied afterwards.

Spotlight (`mdls`) and extended attributes:

```
kMDItemIsScreenCapture        = 1
kMDItemScreenCaptureType      = "display"
kMDItemScreenCaptureGlobalRect= [0.0, 0.0, 1352.0, 878.0]   (points)
kMDItemContentType            = "public.png"
kMDItemWhereFroms             : (absent)
xattrs: com.apple.FinderInfo, com.apple.lastuseddate#PS, com.apple.macl,
        com.apple.metadata:kMDItemIsScreenCapture,
        com.apple.metadata:kMDItemScreenCaptureGlobalRect,
        com.apple.metadata:kMDItemScreenCaptureType, com.apple.provenance
```

The PNG IHDR (read from the header only, not decoded to pixels) is
`2704 x 1756`, colour type 6 (RGBA), 8-bit. 1352 x 878 points at 2x = 2704 x 1756
pixels. The PNG also carries Apple's `iDOT`, `cICP`, `eXIf` (UserComment
`"Screenshot"`) and an XMP `exif:UserComment` of `Screenshot`. These are the
fingerprint of macOS `screencapture`, not of a Pillow re-save.

What this supports: the file is an authentic full-display screen capture taken on
this machine's Retina display, at `17:26:11`. What it does **not** give: the
writing process. macOS does not record the creator PID in any user-readable xattr
on this volume (no `WhereFroms`; `com.apple.provenance`/`com.apple.macl` are opaque
and TCC's grant table is not readable without Full Disk Access).

### 2. Filename scheme — PASS (this is the OLD scheme)

```
$ date -r 1795348571        # local (Asia/Kolkata, +0530)
Sun Nov 22 17:26:11 IST 2026
$ date -u -r 1795348571
Sun Nov 22 11:56:11 UTC 2026
```

The filename epoch decodes to **17:26:11**, and the file's mtime is
**17:26:11.92** — a delta of +0.92 s. This is not a coincidental name: the name is
`int(time.time())` captured at the moment the file was written.

- OLD scheme (`cc0cdcb^`, and still in `main`): `jarvis_{int(time.time())}.png`
  in `Path.home() / "Desktop"`.
- Current candidate scheme (`feat/v28`): `jarvis_%Y%m%d-%H%M%S_%03d.png` under
  `<home>/artifacts/` (verified in `jarvis/tools/system.py`).

So the artifact matches the **OLD** scheme, both in directory (Desktop) and in
name (bare unix seconds).

### 3. The sibling family — PASS (same generator)

All 78 `~/Desktop/jarvis_*.png` were decoded and compared
(`python3` reading `st_mtime` vs the filename integer):

```
78/78 files: filename epoch == mtime within 3s
```

Every sibling — spanning 2026-11-14 → 2026-11-22 — is the old bare-epoch name with
mtime equal to the encoded second, and every sampled sibling carries
`kMDItemIsScreenCapture`. The 17:26 file is the newest member of one consistent
family produced by the old `take_screenshot` code path.

### 4. Current candidate code cannot produce it — PASS

In `feat/v28` `jarvis/tools/system.py`, `take_screenshot` computes
`home = settings.home` and writes `home/"artifacts"/"jarvis_%Y%m%d-%H%M%S_%03d.png"`;
the string `Path.home() / "Desktop"` appears only in the docstring explaining the
old defect. The V28.3 candidate therefore writes inside its profile — confirmed
independently: the isolated probe profile `/tmp/v283f/artifacts/` contains
`jarvis_20261122-174440_047.png` (new scheme, inside the profile). This matches the
count `Desktop before=77 after=77` that the candidate's own isolated probes logged.
The 17:26 artifact is not from current candidate code.

### 5. The old code path is still live in running/available trees — PASS

The executable old line `else Path.home() / "Desktop" / f"jarvis_{int(time.time())}.png"`
is present in 12 trees on this machine, including the production tree the running
backend uses, `main` at `/Users/abhijeetmiskin/AppData/Vantage`:

- The fix landed on `feat/v28` as commit `cc0cdcb` at **2026-11-22 15:23:31 +0530**
  — two hours **before** the 17:26 file. `main`'s `system.py` has not changed since
  2026-11-14, so `main` still has the old code.
- Running processes: `/Applications/Vantage.app` (pid 59237) is connected to the
  backend `pid 8809` (`run.py serve --port 8765`, cwd
  `/Users/abhijeetmiskin/AppData/Vantage`, started **Fri Nov 20 22:51**, no
  `JARVIS_HOME` override). That backend has been holding the OLD code since before
  the fix. It is the only persistent Python backend on the machine.
- The installed app bundle itself is a native Swift binary with an empty
  `Resources/` — it starts/uses the external backend, so the backend code is what
  decides the screenshot path.

### 6. The live backend did NOT execute the capture — PASS (negative evidence)

If the live old-code backend had run `take_screenshot`, it would have written an
audit row. It did not:

```
$ sqlite3 -readonly ~/.jarvis-forge/jarvis.db \
    "SELECT count(*) FROM action_logs WHERE created_at LIKE '2026-11-22%';"
0
$ sqlite3 -readonly ~/.jarvis-forge/jarvis.db \
    "SELECT log_id FROM action_logs WHERE tool LIKE '%screenshot%' OR lower(intent) LIKE '%screenshot%';"
(no rows — ever)
$ sqlite3 -readonly ~/.jarvis-forge/jarvis.db "SELECT max(created_at) FROM action_logs;"
2026-11-20T13:55:39.444458+00:00
$ sqlite3 -readonly ~/.jarvis-forge/jarvis.db "SELECT count(*) FROM scheduled_jobs;"
0
```

Every command path (`POST /command`, `POST /voice/command`, `GET /command/stream`,
the native app) funnels through `core.handle()` → `orchestrator.handle()`, which
calls `self.audit.record(...)` (14 call sites) before/around execution. There is no
scheduled job and no goal invoking a screenshot. The live backend logged dashboard
page loads at 17:26:16 and *rejected* unauthenticated `/tools` calls at 17:27:15,
but no `/command` and no tool execution. Conclusion: the live backend did not take
this screenshot through any path it audits.

### 7. The 11:56 write is not directly attested in any transcript — PASS (search)

In the active project session transcript (`3d877afd-…jsonl`), the Desktop count was

- `77` at 2026-11-22T10:36:18Z (during an isolated V28.2 probe, which logged
  `Desktop before=77 after=77`), and
- `78` at 2026-11-22T12:09:37Z.

The file (11:56:11 UTC) appeared inside that ~93-minute window. The session's
candidate probes each launched with `JARVIS_HOME=/tmp/...`; the ones whose output
was captured wrote into their profile and left the Desktop at 77. No captured
command in any transcript performed the write at 11:56, and the screenshot event
is not in any preserved audit log. The candidate bundle that was *running* at 17:26
is also not preserved: the on-disk `Vantage-V28.3.app` was rebuilt at 18:53 (new
code), so the exact binary that ran at 17:26 cannot be re-read.

## Conclusion

**Generator — determined.** The file was produced by the OLD screenshot code path
— `Path.home() / "Desktop" / f"jarvis_{int(time.time())}.png"` invoked with macOS
`screencapture -x` — executed by a Vantage backend running pre-fix code
(some tree among the 12 that still carry it), not by the current candidate. This
is supported by three independent facts: the bare-epoch name matches mtime to
+0.92 s; 78/78 siblings share the same signature; and the current candidate's
identical tool proves it writes elsewhere with a different name.

**Specific process/trigger — cannot be determined.** The live old-code backend is
excluded by the audit ledger (zero Nov-22 rows, none ever for screenshots). What
remains would be a transient old-code backend launched during the 10:36→12:09
window (a V27/V27.1/V27.2/V27.3/V28/V28.1 candidate app, or the main tree driven
by a manual/agent command) that took a screenshot without a preserved record; the
running binary has since been rebuilt so its exact identity is not recoverable. I
will not name that process: the positive evidence proves the **code path**, not the
**process**, and no transcript or log attests the 11:56 invocation.

Confidence: generator = high (multiple independent signatures); specific process
= undetermined.

## Hardening done (candidate code)

- `jarvis/tools/system.py` `take_screenshot`: the result payload now records
  `creator`, `profile_home`, `output_path`, and `process={pid, argv0}` — provenance
  in the normal result, never pixel content, never the environment, never a
  separate log. A future stray capture can be traced to the profile and PID that
  produced it. The destination logic (profile `artifacts/`, timestamped name) is
  unchanged and was already correct. Verified: `tests/test_v284_screenshot_provenance.py`
  (4 passed) and the neighbouring `test_v282_screenshot_isolation.py` +
  `test_v283_desktop_targeting.py` (35 passed).

## Reported, NOT changed (outside this agent's ownership)

A **second, separate** profile-isolation gap remains in candidate code: the
`capture_screen` vision tool (`jarvis/tools/vision.py:123` → `jarvis/vision/screen.py:29`)
writes to `Path.home() / f"jarvis_screen_{int(time.time())}.png"` — the real user's
home directory, ignoring `ctx.settings.home`. It uses a different name
(`jarvis_screen_…`) and directory (home, not Desktop), so it did **not** produce
`jarvis_1795348571.png`, but it is the same class of isolation break as the one
`cc0cdcb` fixed. `jarvis/vision/screen.py` is not in this agent's ownership, so it
is reported for the lead to route, not edited here. No `~/jarvis_screen_*.png`
file exists on this machine, so it has not fired in practice.

## Data for the lead

- The artifact is real and authentic (full-display `screencapture`), old scheme,
  written at 17:26:11 by old code — **not** by the V28.3 candidate.
- The live backend (pid 8809, main tree, old code) is **excluded** by the audit
  ledger: it has executed nothing on 2026-11-22.
- The exact process is unattributable from preserved evidence; the running
  candidate binary was rebuilt after the event.
- Residual risk: any pre-fix backend still running (or restarted from a tree that
  still has the old line) will write to the real Desktop again. The 12 old-code
  trees and the long-running `main` backend are the standing exposure.