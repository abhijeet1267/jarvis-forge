# V28.7 — the three remaining items, closed or honestly bounded

Committed as `bb6b565` on `feat/v28` (129 commits ahead of `main`). Every
claim below names the command and the result. Where something is not proven,
it says so.

## 1. Desktop typing without keyboard focus — DONE (live, target-witnessed)

The keyboard `type` path refuses a background process because macOS will not
let it hold focus (measured: `type expect_app=vantage-probe` returned
`target_stale`). The supported answer is a new executor operation that writes
`kAXValueAttribute` on a named element — no focus, no posted events.

- New: `set_element_value application= keyword= role= value=` in
  `native/desktop_executor/main.swift` (`opSetElementValue`).
- Allowed roles are stated, not inferred: `AXTextField`, `AXTextArea`;
  `AXSecureTextField` is excluded so a mis-typed keyword cannot leak a password.
- `application=` is required (no frontmost fallback); `keyword`/`role` resolve
  one element; registered in `consumedKeysByOp` so the v28.3 selector guard
  rejects `pid=/window=/x=/y=` before any AX read.
- `verified` is emitted **only** when the value read back equals the value
  requested.

**Live witness (not a claim by the executor):** against the disposable probe's
NSTextView-backed `probe.shortcut`, the write returned `verified` and
readback `"CANONq"`, and the probe's **own** `state.json`
`field_text_length` moved `23 → 6` (= `len("CANONq")`). Re-verified `23 → 3`
for `"Zz9"`. That length is published from inside the probe process, so the
executor cannot fabricate it.

Honest boundary: a SwiftUI `TextField` (`probe.field`) accepts the AX value and
reads it back, but SwiftUI does not reflect external AX writes into its `@State`
binding — a property of that control, documented, not the operation.

**Grant safety:** the live granted binary is untouched — CDHash `785f0ff2`
(baseline), `accessibility=True post_events=True`. Only `vantage-desktop.staging`
(`73862c3a`) was rebuilt. It was **not promoted**; promoting invalidates the
Accessibility grant, which is the user's action to take.

`tests/test_v287_ax_typing.py`: 12 passed (probe up, 0 skipped); 10 passed +
2 skipped (probe down — the live-witness tests skip honestly).

## 2. Inference pipeline — WIRE PROVEN; real model NOT CLAIMED

`scripts/v287_stub_provider.py` (stdlib `http.server`, ephemeral port) speaks the
exact OpenAI shape the adapters emit, read from source first. The real code
accepted it unmodified:

- `propose_code_fix` → diff + exact `old`/`new` → `proposals.create` (real
  whole-file `source_hash`) → `decide(approve)` → `changes.apply` (backup) →
  `mark_applied` → **the disposable repo's own pytest goes from red to green.**
- HTTP lifecycle `/propose-fix` → `/decision` → `/apply-fix` all 200; an
  unapproved apply is refused **409** (the V28.6 fix stays closed).

`tests/test_v287_provider_inference.py`: **10 passed**, deterministic across runs,
no sockets leaked (the two `run.py serve` listeners on the box are pre-existing,
left untouched).

**The line:** `PROVIDER_LIVE_VENDOR_CALL: NOT MEASURED`. The stub computes the
answer from the bytes it received; it is not a model reasoning. Real inference
needs the user's own key (`JARVIS_LLM_API_KEY` / `JARVIS_AI_PROVIDER` /
`JARVIS_LLM_MODEL`, or AI Settings). No Keychain was read.

## 3. Native coding screen — wired, rendered, and a real bug fixed

The Coding view renders against the live backend and reports the truth: backend
**Unavailable**, both reasons named (Claude Code binary absent; model provider
`openai` absent), Propose/Apply disabled with an explanation. Screenshot:
`/tmp/v287render/coding2.png`.

**Bug found and fixed while verifying:** the Apply closure called
`openWorkspace(path: proposal.path)`. But `proposal.path` is the file *inside*
the workspace (`target_path`, resolved server-side via
`workspace.contain(...)`), so re-opening a workspace from it fabricated the
wrong workspace and would be refused 403. The proposal now carries the
`workspaceID` captured at propose time and Apply addresses the workspace by id.
Fixed in both `ContentView.swift` and the render harness.

## Regression

`tests/` filtered to desktop/coding/proposal/planner/route/guard/phase25/v28/
mission: **1318 passed, 6 skipped, 0 failed**. `swift build` clean (the
`Sendable`/`APIClient` warning is pre-existing). The README route count was
corrected 229 → 230 (the `/proposals/{id}/decision` route from `9a2d53e`).

## What remains for the user

- **Real-model inference:** supply a provider key and re-run the lifecycle; the
  only step between "the wire works" and "a model reasoned".
- **Promote the executor** (optional): `build.sh --promote` to expose
  `set_element_value` to the running app — this invalidates the Accessibility
  grant and needs re-adding in System Settings.