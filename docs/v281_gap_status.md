# V28.1 — Gap status

## GAP 3 (packaged desktop): a real targeting defect, not a permission problem

This correction matters because the previous campaign reported the desktop path
as RUNTIME_VERIFIED. Re-testing it produced a different answer.

**What was tested.** The disposable AppKit probe (`tools/input_probe`) plus the
executor binary **as bundled inside `Vantage-V28.app`** — not the dev-tree copy.

**What was found, in order:**

1. The bundled executor is byte-identical to the dev one
   (sha256 `4c7d2a7c5368bbcd5…`) and reports `accessibility: true`,
   `post_events: true`, `screen_capture: true`. So it is **not** a missing
   permission, and **not** a TCC identity difference between bundle and
   checkout — the CDHash is the same (`785f0ff2aad53be6…`).
2. It genuinely posts events: `click x=194 y=349` returns
   `performed_unverified` with "the event was accepted".
3. But the probe's own state file never changed — `clicks: 0` after a posted
   click on its reported target.
4. Root cause: **the probe window was not frontmost** (Safari, Chrome and Claude
   were). Input posted at screen coordinates goes to whatever is in front.
5. Worse, and the actual defect: `inspect pid=<probe-pid>` **silently read
   Safari**. `opInspect` only accepts `application=`; an unrecognised selector
   is ignored, `resolveApplication("")` then returns the frontmost app, and the
   caller is told `status: verified` about a window it never named.

**Why this is not fixed here.** The fix lives in `native/desktop_executor/main.swift`
and requires a rebuild. A rebuild changes the CDHash of an ad-hoc-signed binary,
which is exactly what macOS keys the Accessibility/PostEvent grant to — the
executor's own `identity` output says so:

> "a TCC grant follows this code identity. An ad-hoc signature is not stable
> across rebuilds, so rebuilding in place may require the grant again."

Rebuilding to fix targeting could therefore remove the desktop capability
entirely. That trade is the user's to make, not a side effect of a campaign.

**The smallest correct fix**, for whoever does it: in `resolveApplication`, treat
a non-empty selector that matches nothing as `target_not_found` (it already does)
**and** make `inspect`/`read_element`/`press_element`/`verify_change` refuse a
call whose arguments contain a selector key they do not understand, rather than
falling through to frontmost. An omitted selector may still mean "frontmost";
a *mistyped* one must never.

**A mistake the lead made, recorded so it is not repeated.** Two clicks were
posted at screen coordinates while the user's own applications were frontmost.
No typing was sent and nothing destructive was posted, but a stray click can
still land in a live window. Posting coordinate input is only safe when the
target has been confirmed frontmost first — which is precisely what this defect
prevents. Testing stopped as soon as it was understood.

## GAP 1 (packaged browser): measured, decision pending

| Component | Size |
|---|---|
| `playwright/driver/node` (one arm64 binary) | 141 MB |
| `playwright/driver/package` | 14 MB |
| Total playwright package | ~155 MB |
| Current app | 107 MB |
| App if fully bundled | ~262 MB |

Bundling everything more than doubles the app. The open question a worker is
answering: whether the bundle needs the Python package, the Chromium build (which
lives in `~/Library/Caches/ms-playwright`, outside the bundle), or both — and
whether a pinned optional download is a better product than a 262 MB app.

Until then the app states the capability is absent. It no longer tells a user of
the `.app` to run `pip install`, which they cannot act on.

## GAP 2 (coding): addressable, in progress

`coding.available` reports false because `agent_cli_path()` looks for a `claude`
executable and none exists on this machine. That failure is honest and stays.
A provider-backed path is being built against the live 9router gateway
(127.0.0.1:20128, health 200), which can do real inference.

## GAP 4 (multi-agent product experience): mechanism proven, product surface in progress

Parallel execution is real and measured. What makes it *multi-agent* rather than
"several tool calls at once" is a decomposition layer that assigns specialised
branches and merges their results — being built now.