# V28.7 — Typing into a named element without keyboard focus (`set_element_value`)

## What problem this solves

The native desktop executor could **click** a target, but it could not **type**
into one from a background process. macOS will not let a background process hold
keyboard focus. Measured repeatedly:

```
vantage-desktop type text=... expect_app=vantage-probe
-> status: target_stale
   "the frontmost application is Safari, not vantage-probe; nothing was typed"
```

Safari reclaims focus between the `focus` call and the `type` call, so the
keyboard path (`opType`) — which posts `CGEvent` keystrokes at whatever macOS has
focused — can never reliably reach an unfocused window. That guard is **correct
and stays**: typing into whatever happens to be frontmost is exactly what must
never happen.

The supported answer is the Accessibility value path: set
`kAXValueAttribute` on the element itself. That writes the element's value
directly, posts no keyboard events, and does not require the application to be
frontmost.

## What was added

One new operation in `native/desktop_executor/main.swift`:

```
set_element_value application=<name> keyword=<id-or-keyword> role=<role> value=<text>
```

Implementation: `opSetElementValue(...)`.

### Identity rules — same as every other element op

- `application=` is **required**. There is no fallback to the frontmost
  application; omitting it is refused with `blocked / application_required`. This
  is deliberate: the entire purpose is to write into a target the caller named,
  and falling back to "frontmost" is the v28.3 defect this executor already
  closed for `inspect`.
- `keyword=` / `role=` resolve exactly one element inside the named application
  through the existing `locate(...)` helper, so an ambiguous keyword is refused
  (`target_ambiguous`), never guessed.
- The operation's consumed keys are registered in `consumedKeysByOp`:

  ```swift
  "set_element_value": ["application", "keyword", "role", "value"],
  ```

  so the v28.3 `rejectUnconsumedKeys` guard governs it like every other op. A
  stray selector such as `pid=`, `window=`, `x=` or `y=` is refused with
  `blocked` before any AX read. It does **not** consume `expect_app`: it does not
  use the focus-based keyboard path.

### What it refuses

| Condition | Status | Reason |
|---|---|---|
| no `application=` | `blocked` | `application_required` (no frontmost fallback) |
| no `value=` key | `blocked` | `value_required` (an empty `value=` clears the field) |
| element not found | `target_not_found` | names the app + keyword |
| role not a text field | `blocked` | `refused_role`, e.g. `AXButton` |
| `AXValue` not settable | `blocked` | reports `AXError` and `settable=false` |
| `AXUIElementSetAttributeValue` errors | `failed` | reports the `AXError` |
| readback unreadable | `failed` | a write that cannot be confirmed is not a success |
| readback ≠ requested | `failed` | reports both strings |

The allowed roles are `AXTextField` and `AXTextArea`. `AXSecureTextField` is
deliberately excluded: macOS never publishes a secure field's value, and writing
it is the exact leak this tool must never perform.

### Verification — `verified` only from a readback

After the setter returns, the operation **reads the value back** with
`AXUIElementCopyAttributeValue(element, kAXValueAttribute, …)` and only reports
`verified` when the readback string equals the requested string. The return code
of the setter is not treated as an outcome, because an application can accept the
call and discard it.

## Measured result (2026-11-23, this machine)

Disposable target: `tools/input_probe/vantage-probe`, built from
`tools/input_probe/main.swift`. Probe exposes `probe.field` (SwiftUI
`AXTextField`) and `probe.shortcut` (NSTextView-backed `AXTextArea`), confirmed
with `vantage-desktop.staging inspect application=vantage-probe depth=4`.

### The AX write works, and is witnessed by the probe itself

Target `probe.shortcut` (AXTextArea, initial text `"Select all of this text"`,
length 23):

```
$ vantage-desktop.staging set_element_value \
    application=vantage-probe keyword=probe.shortcut role=AXTextArea value=CANONq
{"status":"verified", "requested":"CANONq", "readback":"CANONq",
 "set_ax_error":0, ...}
```

Independent witness — the probe's **own** state file
`/tmp/vantage_probe_app/state.json` (written from inside the probe process by its
`NSTextView` delegate), `field_text_length`:

- before: **23**
- after:  **6** (`len("CANONq")`)

A re-read via `read_element` returns `AX value = 'CANONq'`.

### The SwiftUI field accepts the AX value but does not update its SwiftUI binding

The task's example keyword `probe.field` is a SwiftUI `TextField`. Its AX value
is set and reads back correctly across processes:

```
$ vantage-desktop.staging set_element_value \
    application=vantage-probe keyword=probe.field role=AXTextField value=CANONq
{"status":"verified", "readback":"CANONq", "set_ax_error":0}
$ vantage-desktop.staging read_element application=vantage-probe keyword=probe.field
-> AX value = 'CANONq'      # persists; a second write (value=Zz9) also sticks
```

However, the probe's own `state.json` `text` / `last_action` did **not** change,
because SwiftUI's `@State` binding does not observe an external `AXValue` write
to its bridge. **This is a property of that target, not of the operation.** On the
NSTextView-backed control the write is fully propagated and independently
witnessed (above). The operation's own `verified` verdict is based on the AX
readback, which is the strongest confirmation AX offers; for a SwiftUI control
that does not reflect external writes, an independent behavioural witness is
unavailable from this fixture.

## Refusal paths (measured)

| Invocation | Result |
|---|---|
| `application=some-other-app ...` | `target_not_found` — "no running application matches some-other-app"; no fallback |
| `keyword=probe.click role=AXButton value=X` | `blocked`, `refused_role:"AXButton"` |
| no `application=` | `blocked`, `application_required` |
| `... pid=999 ...` | `blocked`, `unconsumed:["pid"]` (v28.3 guard) |
| no `value=` | `blocked`, `value_required` |
| `keyword=no.such.thing ...` | `target_not_found` |

## The keyboard `type` guard is untouched

`opType` and `opKey` still require `expect_app` and still refuse when the
frontmost application does not match. Re-measured after this change:

```
$ vantage-desktop.staging type text=hello expect_app=vantage-probe
{"status":"target_stale",
 "reason":"the frontmost application is Safari, not vantage-probe; nothing was typed..."}
```

No guard on the existing type/key/focus/element ops was weakened or removed.

## The live (granted) binary is unchanged

Build went only to staging. Before and after:

```
$ ./native/desktop_executor/build.sh --status
  desktop_executor/vantage-desktop          CDHash=785f0ff2aad53be6d4282910d4afee7fdff89ade
  desktop_executor/vantage-desktop.staging  CDHash=73862c3a294e8c7cffa190750478ccc4c5599f71
Grant state, read from the live binary itself:
  accessibility=True post_events=True
```

- LIVE `vantage-desktop` is **byte-identical** to before this work
  (`785f0ff2…`), still granted (`accessibility=True`, `post_events=True`). It was
  never promoted, overwritten or re-signed.
- The new operation exists only in `vantage-desktop.staging`
  (`73862c3a…`), which retains its own AX/post-event grant on this machine
  (`accessibility=True post_events=True`).

## Tests

`tests/test_v287_ax_typing.py` (12 tests):

- `set_element_value` is in the dispatch and in `consumedKeysByOp` with its real
  parameters and no `expect_app`;
- the v28.3 guard refuses `pid` / `window` / `x` / `y`;
- the implementation posts no keyboard events and calls
  `AXUIElementSetAttributeValue` on `kAXValueAttribute` with a readback;
- `verified` is emitted only after the readback comparison;
- the staged binary refuses an unrecognised selector (and a non-text role);
- the AX write is witnessed by the probe's own `field_text_length` (integration,
  skipped when there is no running probe or no staging binary).

`tests/test_desktop_guard_audit.py`'s operation ledger was extended with one
additive entry for `set_element_value` (it enumerates every dispatch case and
fails on a case it has no decision for — this is the ledger's own required
bookkeeping, not a weakening of any assertion).

## What the user must do

Nothing is required to keep the current (granted) behaviour — the live binary is
untouched. To make `set_element_value` available to the running app, the staged
binary must be promoted (`./native/desktop_executor/build.sh --promote`), which
**changes the code identity and invalidates the Accessibility grant**; the
binary must then be re-added in System Settings → Privacy & Security →
Accessibility. That promotion was intentionally not performed here.