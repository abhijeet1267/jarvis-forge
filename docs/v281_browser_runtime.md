# Browser runtime in the packaged app (v2.81) — packaging contract

**Owner of this contract:** the packaging step (`macos/Vantage/assemble_app.sh`),
implemented by whoever owns packaging (Agent 19 / lead). This document is the
spec; the probe that reports capability at runtime is
`scripts/v281_browser_capability.py`, and its test is
`tests/test_v281_browser_capability.py`.

Everything below is **measured on this machine (arm64 macOS, Python 3.11.18,
Playwright 1.65.2)**, not estimated. The commands and their output are recorded
inline so a later session can re-verify.

---

## 0. The one-paragraph decision

**Recommend OPTION A — bundle the Python `playwright` package (161 MB) and set
`PLAYWRIGHT_BROWSERS_PATH` to a browser build the app controls**, but see §4 for
the smaller variant that is the honest default: the app is 108 MB today and full
Playwright makes it ~269 MB. The Python package is *what the app is missing*
(today the bundle excludes it, so every browser tool dies). The Chromium browser
is **not** strictly required inside the bundle *if* the machine already has one
under `~/Library/Caches/ms-playwright` — but relying on a user's cache is a
correctness hazard, because that cache is shared, mutable, per-user, and may be
absent on a fresh Mac. The decision, with sizes and failure modes, is in §4;
the recommendation and its exact assemble_app.sh change are in §5.

---

## 1. What browser automation actually needs (two independent things)

Browser automation is **two** separable dependencies. A bundle can have one and
not the other, and the failure messages must differ.

| # | Dependency | Where it lives | Who ships it normally |
|---|------------|----------------|------------------------|
| 1 | The Python package **`playwright`** (+ runtime deps `greenlet`, `typing_extensions`) | `site-packages/playwright` | `pip install playwright` |
| 1a | └ the **driver**: a bundled Node.js executable `driver/node` and the driver JS `driver/package` | inside the package | shipped *with* the package |
| 2 | A **Chromium build** (headless shell) | `PLAYWRIGHT_BROWSERS_PATH`, default `~/Library/Caches/ms-playwright` | `playwright install chromium` |

The package carries the *driver* but **not the browser**. At launch the driver
looks for the browser under the browsers path, keyed by the revision pinned in
`playwright/driver/package/browsers.json`. Proven by execution:

```
$ .venv/bin/python -c "import playwright, os; print(os.path.dirname(playwright.__file__))"
.../.venv/lib/python3.11/site-packages/playwright

# browsers.json (what revision the driver expects):
"chromium":               { "revision": "1255", ... }
"chromium-headless-shell":{ "revision": "1255", ... }

# resolution (driver/package/lib/coreBundle.js):
#   registryDirectory = PLAYWRIGHT_BROWSERS_PATH || ~/Library/Caches/ms-playwright
#   dir = registryDirectory/chromium_headless_shell-<rev>/chrome-headless-shell-mac-arm64/chrome-headless-shell
```

### Measured sizes (bytes on disk)

| Component | Size |
|-----------|------|
| `playwright/` whole | **161 MB** |
| └ `driver/node` (one arm64 Mach-O) | **140.5 MB** |
| └ `driver/package` (driver JS) | 13.3 MB |
| └ `_impl` + `async_api` + `sync_api` (client) | ~6.6 MB |
| `greenlet` (runtime dep of the client) | 1.5 MB |
| `typing_extensions.py` | <1 MB (already in bundle today) |
| **Chromium headless shell** (`chromium_headless_shell-1255`, headless-only) | **206 MB** |
| Chromium full build (`chromium-1255`) | 377 MB |

**The product only ever launches Chromium headless.** `BrowserController.create_session`
defaults `headless=True` and no product path passes `headless=False` (only a test
doc does). Headless launch needs **only the headless shell (206 MB)**, *not* the
full Chromium build (377 MB). Proven: pointing the driver at a browser dir that
contained *only* `chromium-1255` (the full build) failed with "Executable doesn't
exist"; pointing it at *only* `chromium_headless_shell-1255` launched and read a
page.

---

## 2. The measured failure modes (so the probe can name the right one)

Each was produced by isolating the missing piece and running a real launch.

### 2a. Package missing (the current shipped app)

The bundle runs `rsync ... --exclude 'playwright'`, so inside `.app` the import
fails and browser tools report unavailable.

```
$ PYTHONPATH=<dir with playwright/, greenlet/, typing_extensions.py removed> \
    python -S -E scripts/v281_browser_capability.py --json
{ "available": false,
  "package_present": false,
  "chromium_present": false,
  "reason": "The playwright Python package is not installed in this runtime. ..." }
exit 3
```

Actual driver error when only `node` is dropped from an otherwise-present package:

```
playwright._impl._errors.Error: This installation of Playwright does not include
Node.js. Set PLAYWRIGHT_NODEJS_PATH pointing to Node.js executable.
```
→ the Python package **must** include `driver/node`; you cannot ship `playwright/`
"minus the big binary" and expect it to start.

### 2b. Package present, browser missing

```
$ PLAYWRIGHT_BROWSERS_PATH=/tmp/empty python scripts/v281_browser_capability.py --json
{ "available": false, "package_present": true, "chromium_present": false,
  "reason": "The playwright package is installed, but no matching Chromium build
             (revision 1255) was found under /tmp/empty. ..." }
exit 3

# driver's own message:
playwright._impl._errors.Error: BrowserType.launch: Executable doesn't exist at
  /tmp/empty/chromium_headless_shell-1255/chrome-headless-shell-mac-arm64/chrome-headless-shell
```

This is a **different fix** from 2a (install a browser, not a package), which is
why the probe reports the two separately.

---

## 3. Options evaluated (sizes are bundle deltas over today's 108 MB)

### (a) Bundle everything — package + Chromium

- **Cost:** package **+161 MB** + headless shell **+206 MB** = **~+367 MB** →
  app **~475 MB**.
- **Failure mode:** essentially none at runtime (fully self-contained); the cost
  is size and that the `.app` carries a second copy of Chromium.
- Variant **(a-lite): package + headless shell only, browsers inside the
  package** using `PLAYWRIGHT_BROWSERS_PATH=0`, which makes the driver resolve
  browsers from `<driver/package>/.local-browsers`. Proven to launch:
  ```
  $ PLAYWRIGHT_BROWSERS_PATH=0 python -S <staged>/launch.py   # prints page text
  ```
  Still needs the env var set (see §5); cost ~+367 MB.

### (b) Bundle the package, **reuse the machine's `~/Library/Caches/ms-playwright`**

- **Cost: package only, +161 MB** → app **~269 MB**. No browser in the bundle.
- **How it works:** with no `PLAYWRIGHT_BROWSERS_PATH` set, the driver resolves
  browsers to the default per-user cache. If a compatible build is there, launch
  succeeds. **Proven end-to-end**, even under the bundle's own interpreter:
  ```
  # staged package + the BUILT app's interpreter + the machine cache, no env var:
  $ PYTHONPATH=<staged pkg> PYTHONNOUSERSITE=1 \
      Vantage.app/Contents/Resources/python/bin/python3.11 launch.py
  IMPORTED_FROM: <staged>/playwright
  TEXT: VANTAGE_BUNDLE_OK
  VERSION: 159.0.8154.6
  RESULT: OK
  ```
- **Failure mode:** the cache may be **absent** (fresh Mac), **wrong revision**
  (a different Playwright version installed its own `chromium_headless_shell-XXXX`),
  or **deleted** by the user / a cache cleaner / `playwright uninstall`. In any of
  those the browser tools fail with 2b inside a shipped app — the exact defect
  this work exists to remove. It is also a cross-app shared directory the app
  does not own.

### (c) First-use installer that downloads the pinned browser

- **Cost:** 0 in the bundle for the browser (+161 MB package, since the installer
  needs the driver), plus **206 MB downloaded on first use**.
- **Integrity:** Playwright's own installer downloads over HTTPS and retries, and
  writes an `INSTALLATION_COMPLETE` marker; it does **not** print or verify a
  pinned sha256 in the extract path on this version (checked in
  `driver/package/lib/coreBundle.js` `downloadBrowserWithProgressBar*`). So
  "integrity verification" here is HTTPS + Playwright's marker, **not** a hash you
  can pin from outside without re-implementing the channel. A checksum-pinning
  wrapper would have to download the zip itself and verify against a hash this
  project re-pins on every Playwright bump — real maintenance.
- **Failure mode:** requires network **and user consent at first browser use**;
  offline users get no browser; it downloads *into the shared cache* (or a
  bundle path) with the same ownership caveats as (b). It must never run silently.

---

## 4. Decision

The package (161 MB) is **mandatory in every option** — without it nothing
launches, and `driver/node` cannot be dropped. The real question is only the
**browser (206 MB)**.

| Option | Bundle delta | Total app | Runtime failure mode |
|--------|-------------:|----------:|----------------------|
| (a) package + Chromium bundled | +367 MB | ~475 MB | none (self-contained) |
| (b) package only, reuse user cache | +161 MB | ~269 MB | fails if cache absent/wrong-rev/deleted |
| (c) package + first-use download | +161 MB now, +206 MB later | ~269 MB + download | fails offline / if user declines |

**Recommendation: (b) as the default, with (c) as the repair path — and the
probe/`--repair` in `scripts/v281_browser_capability.py` already implements the
repair half.** Rationale:

1. **(b) is the smallest change that actually makes the shipped app browse** for
   the normal case (this Mac already has a valid Chromium), and it is **proven**
   to work under the bundle's own interpreter.
2. **206 MB of duplicated Chromium in every app copy is poor value** when the
   product only ever needs the headless shell and the machine usually already has
   one. (a) is defensible only if "must work on a machine that has never run
   Playwright, fully offline" is a hard requirement — it is not stated.
3. **(b)'s failure mode is real**, so it must be *reported*, not assumed away:
   when the cache is missing or wrong-revision, the app must say "browser
   automation is unavailable because no Chromium build is present" and offer
   `--repair` (which runs the pinned installer with explicit user consent). That
   is exactly §2b + the `--repair` path — no silent download.
4. If the lead later decides offline-first must ship, **flip to (a-lite)**:
   bundle only `chromium_headless_shell-1255` and set `PLAYWRIGHT_BROWSERS_PATH=0`;
   the probe already detects this layout.

> **Bottom line for the lead:** ship the Python package (**+161 MB**) and do
> **not** bundle Chromium by default; reuse the machine's cache and make the
> `--repair` path report + install when it is missing. If a fully offline,
> first-launch-works guarantee is required, bundle the **headless shell only**
> (+206 MB) and set `PLAYWRIGHT_BROWSERS_PATH=0`.

---

## 5. Exact `assemble_app.sh` change (the contract Agent 19 implements)

Current step (line ~64-73) stages site-packages **excluding** playwright:

```bash
VENV_SITE="${PROJECT_DIR}/.venv/lib/python3.11/site-packages"
if [ -d "${VENV_SITE}" ]; then
    rsync -a --exclude '__pycache__' --exclude '*.pyc' \
          --exclude 'playwright' --exclude 'pip' --exclude 'setuptools' \
          --exclude 'pytest' --exclude '_pytest' --exclude 'pygments' --exclude 'pypdf' \
          "${VENV_SITE}/" "${RESOURCES}/site-packages/"
fi
```

### 5.1 Option (b) — recommended: stop excluding playwright

**Change:** delete `--exclude 'playwright'` from the rsync. That ships the whole
package (node + driver + client) and `greenlet` (already included) — **+161 MB**.

```bash
    rsync -a --exclude '__pycache__' --exclude '*.pyc' \
          --exclude 'pip' --exclude 'setuptools' \
          --exclude 'pytest' --exclude '_pytest' --exclude 'pygments' --exclude 'pypdf' \
          "${VENV_SITE}/" "${RESOURCES}/site-packages/"
```

**Do NOT also exclude `driver/node`** — proven: without it the driver cannot
start (§2a).

**No environment variable is required for (b):** with no
`PLAYWRIGHT_BROWSERS_PATH`, the driver resolves to `~/Library/Caches/ms-playwright`
on its own. (Setting `PYTHONNOUSERSITE=1`, which BackendManager already does, is
sufficient isolation.)

- If you want the app to *prefer* a cache even when the launching shell has
  `PLAYWRIGHT_BROWSERS_PATH` set to something bad, the packaging-safe place to
  pin it without touching Swift is a **`sitecustomize.py`** dropped into
  `Resources/site-packages/` (that dir is already on the backend's `PYTHONPATH`):
  ```python
  import os
  os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH",
                        os.path.join(os.path.dirname(__file__), "..", "browsers"))
  ```
  Proven: with `PLAYWRIGHT_BROWSERS_PATH` unset in the parent, the staged
  `sitecustomize.py` set it and a real page launched. **Only do this if bundling a
  browsers dir** (option a-lite); for option (b) it is unnecessary.

### 5.2 Option (a-lite) — if offline-first is required: also bundle the headless shell

After the packages step, add (browsers come from the *build* machine's cache; this
is a build-time copy, not a runtime download):

```bash
    # Bundle the headless Chromium the driver expects (identified by the
    # revision in the packaged package's browsers.json -- do not hardcode 1255).
    BROWSER_REV="$(python3 -c 'import json,sys; \
      p="'"${RESOURCES}"'/site-packages/playwright/driver/package/browsers.json"; \
      d=json.load(open(p)); print(next(e["revision"] for e in d["browsers"] \
      if e["name"]=="chromium-headless-shell"))')"
    SRC_BROWSER="${HOME}/Library/Caches/ms-playwright/chromium_headless_shell-${BROWSER_REV}"
    if [ -d "${SRC_BROWSER}" ]; then
        mkdir -p "${RESOURCES}/browsers"
        rsync -a "${SRC_BROWSER}/" \
              "${RESOURCES}/browsers/chromium_headless_shell-${BROWSER_REV}/"
    else
        echo "    ! no chromium_headless_shell-${BROWSER_REV} in the build cache;" >&2
        echo "      run 'playwright install chromium --only-shell' first." >&2
    fi
```

…and set `PLAYWRIGHT_BROWSERS_PATH=0` **or** point it at `Resources/browsers`
(via the `sitecustomize.py` above). `PLAYWRIGHT_BROWSERS_PATH=0` uses the
browsers-inside-the-package location `<driver/package>/.local-browsers`; if you
prefer a separate `Resources/browsers` dir, use the sitecustomize form with that
path. Either is proven to launch.

### 5.3 Codesigning — verified safe

`assemble_app.sh` runs `codesign --force --deep -s - "${APP_BUNDLE}"`. This
re-signs the bundled `driver/node` (which ships hardened-runtime with
`allow-jit`/`allow-dyld-environment-variables` entitlements) and the
`chrome-headless-shell` (already adhoc/linker-signed). **Verified:** ad-hoc
`--deep` re-signing both, then launching through them end-to-end, still ran
JavaScript and read a page (`TEXT=VANTAGE_BUNDLE_OK`). The re-sign strips the
node entitlements but modern arm64 Node runs correctly without them for this use.
No packaging change needed for signing.

---

## 6. Runtime contract (already implemented, for reference)

`jarvis/tools/browser_controller.py` treats Playwright as optional and reports
`PLAYWRIGHT_MISSING` differently inside a bundle vs a checkout. That is correct
and stays. The probe in `scripts/v281_browser_capability.py` is the operator/
diagnostic view of the same two conditions:

```
$ python scripts/v281_browser_capability.py            # human
browser automation: AVAILABLE / UNAVAILABLE + reason
  package present / chromium present / pinned chromium / expected browser path

$ python scripts/v281_browser_capability.py --json     # machine (exit 0 avail / 3 not)
$ python scripts/v281_browser_capability.py --repair   # explicit, consented install
```

`--repair` **never downloads silently**: it prints the exact command, asks for
confirmation unless `--yes` is passed, and refuses inside a bundle when the
*package* (not the browser) is the missing piece, because "pip install" is not an
instruction a bundle user can follow.

---

## 7. Risks / caveats

- **(b) depends on a directory the app does not own.** `~/Library/Caches/ms-playwright`
  is per-user, shared across Playwright versions, and deletable. The probe exists
  to turn that into a *clear message* instead of a mystery failure; `--repair`
  turns it into a fix. This is the accepted cost of not shipping +206 MB.
- **Revision drift.** The bundled package pins a revision; a user with a *newer*
  Playwright installed has a different `chromium_headless_shell-XXXX` and will
  hit §2b until `--repair`/bundling. (Probe reads the revision from the shipped
  `browsers.json`, so it reports the right number.)
- **Size accounting** uses `du` apparent sizes; the DMG's compressed size will be
  lower (Chromium and Node compress well). The decision uses on-disk deltas.
- **Not live-verified inside a signed, notarized `.app` launched via Finder.**
  Verified under the bundle's own interpreter and staged package with the real
  cache; the Swift spawn/NOTARY path is outside this task (and `BackendManager`
  ownership). The pieces proven here are exactly the pieces that path runs.
- **`scripts/v281_browser_capability.py` was picked up into a built
  `Vantage.app` build artifact** during this session (the artifact is gitignored);
  that copy is stale and irrelevant. Only the repo file is the deliverable.

---

## 8. Evidence index (re-run commands)

```bash
# capability probe, this machine (expect AVAILABLE):
.venv/bin/python scripts/v281_browser_capability.py

# the test that proves available / package-missing / browser-missing / reuse-cache:
.venv/bin/python -m pytest tests/test_v281_browser_capability.py -q -p no:cacheprovider
# -> 5 passed
```