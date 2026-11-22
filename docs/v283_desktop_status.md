# V28.3 — Desktop targeting status

**State: the fix is IN SOURCE AND STAGING ONLY. The granted live binary is
unchanged. Activating the fix is the user's decision and will likely require
re-granting Accessibility.**

## The defect (fixed in source)

`opInspect` (and `read_element` / `press_element` / `verify_change`) take an
`application=` selector. An **unrecognised** selector key — e.g. `pid=` — was
silently ignored: the key dropped out of `params`, `resolveApplication("")`
returned `NSWorkspace.frontmostApplication`, and the caller was told
`status: verified` about a window it never named.

Measured on this machine (old binary, rebuilt to `/tmp/vd-axmeasure` from the
pre-fix source): `inspect pid=99999` returned **Safari** (pid 10982) with
`status: verified`. A typo'd or unsupported selector read a window the caller
did not choose.

## The fix (section: "Selector strictness" in `main.swift`)

* An **omitted** selector still means "frontmost" (a legitimate default).
* A **provided-but-unrecognised** selector is **refused** before anything is
  read or posted, with a `blocked` status naming the key it did not understand:

  ```
  {"status":"blocked",
   "reason":"inspect does not understand pid=99999. This operation names its
             target only with application=, and does not fall back to the
             frontmost application when it is given a selector it cannot use;
             nothing was read or performed.",
   "unconsumed":["pid"], "accepted":["application","depth"]}
  ```
* `application=` works exactly as before.
* The `expect_app` / `expect_window_id` staleness guards are untouched.

The guard is a per-operation table, `consumedKeysByOp`, plus `rejectUnconsumedKeys(op)`
called **before** the dispatch `switch` — so a refused request never reaches
`resolveApplication`, `AXUIElementCreateApplication` or the window list.

## Proof that it works (staging binary `c798d2ff…`)

All readings below are from `native/desktop_executor/vantage-desktop.staging`.
No input was posted; no user window was targeted.

| Command (staging) | Result |
|---|---|
| `inspect application=vantage-probe depth=2` | `verified`, application=`vantage-probe`, pid=`61174`, 11 elements — **read the disposable probe** |
| `inspect pid=61174` | `blocked`, `unconsumed=["pid"]`, exit 2 — **refused, did not read anything** |
| `inspect pid=12345` / `window=foo` | `blocked`, exit 2 |
| `read_element pid=123 keyword=Save` | `blocked`, exit 2 |
| `press_element pid=123 keyword=Save` | `blocked`, exit 2 (refused before any AXPress) |
| `verify_change pid=123 …` | `blocked`, exit 2 |
| `inspect depth=1` (omitted selector) | `verified`, frontmost app — legitimate default preserved |
| `focus application=vantage-probe window=Nonexistent` | `target_not_found` — `window=` still consumed by `focus` |
| `windows application=vantage-probe` | `verified`, 1 window — unchanged |

The disposable probe was `tools/input_probe/vantage-probe` (pid 61174), launched
and left on screen for the read-only proof, then closed. It is the target of the
first row and proves `application=` selects the named app, not the frontmost one.

## The live (granted) binary is unchanged

`./native/desktop_executor/build.sh --status` after the work:

```
  desktop_executor/vantage-desktop          CDHash=785f0ff2aad53be6d4282910d4afee7fdff89ade
  desktop_executor/vantage-desktop.staging  CDHash=c798d2ffaa97234ae39d784ff05c0aacaaef9934
Grant state, read from the live binary itself:
  accessibility=True post_events=True
```

The live CDHash is still `785f0ff2…` (the one macOS was granted) and it still
reports `accessibility=True post_events=True`. The new code exists only in the
staging artifact `c798d2ff…`. Nothing was promoted, moved, deleted or re-signed.

## What the user must do to activate the fix

```
cd native/desktop_executor
./build.sh --promote        # replaces the granted binary with the staging build
```

**This will likely invalidate the Accessibility grant.** macOS keys the grant to
the binary's code identity (its CDHash), and this is an ad-hoc-signed binary
whose identity changes on every rebuild — the build script's own measured note
records exactly this: a rebuild changed the CDHash and a grant toggled on twice
in System Settings stopped applying, with no error. After promoting, the user
will almost certainly have to remove the old `vantage-desktop` entry in
**System Settings → Privacy & Security → Accessibility** and add the new one
again. The decision to trade a rebuild for the targeting fix is the user's, not
something done as a side effect.

If the user prefers to keep the current grant working, the fix stays dormant in
staging and the live binary keeps the silent-frontmost behaviour; the safer
workaround until then is to never pass a selector other than `application=`,
which is the only one the live binary honours.

## Tests

`tests/test_v283_desktop_targeting.py` (new) asserts the contract at the source
level — it parses `consumedKeysByOp` and `rejectUnconsumedKeys`, replays the
guard's decision, and checks the guard runs before the dispatch and reads no
application. It also exercises the staging binary (`blocked` + exit 2) when one
is built, and skips otherwise.

Against the fixed source: **32 passed**.

Against the pre-fix source (`git show HEAD:native/desktop_executor/main.swift`):
**28 failed, 4 deselected**, first failure at
`test_the_executor_declares_a_consumed_keys_table`:

```
E  AssertionError: consumedKeysByOp was not found; without it the executor has no
   declared contract for which selector keys each operation consumes, so an
   unrecognised key would be read as 'the frontmost application' again (the v28.1
   GAP 3 defect)
```

Existing suites unaffected: `test_desktop_guard_audit.py` 52 passed;
`test_desktop_native.py` + `test_desktop_planner.py` + `test_recorder.py` pass
except one **pre-existing, unrelated** failure
(`test_nothing_ranked_external_is_ungated`: `restore_from_trash` is
`risk=EXTERNAL, requires_confirmation=False` in `jarvis/tools/files_ops.py`,
which this work did not touch).