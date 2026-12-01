# VANTAGE — Window Lifecycle GUI Acceptance Report

**Date:** 2026-11-27
**Build tested:** `/Applications/Vantage.app`, installed 2026-11-26, source `1d5df95`
**Mode:** no rebuild, no reinstall, production profile `~/.jarvis-forge`
**Evidence:** `/tmp/vantage-accept/tool/` (volatile) — all readings reproduced inline below

> **This report replaces an earlier draft of the same date.** That draft's
> A/D/B/J conclusions were built on two broken measurement tools and are
> withdrawn; the corrections are listed in §"Why the first numbers were wrong".

---

## Verdict

| Case | What it checks | Result |
|---|---|---|
| **A** | Close → Dock click restores the window | **PASS** (window returns; new window object) |
| **B** | Minimize → Dock click restores | **PASS** |
| **C** | Hide → reactivate shows the window | **PASS** |
| **D** | ⌘W → reopen, **previous state remains** | **FAIL** — window returns on Home, not the saved screen |
| **F** | Close/reopen while streaming → conversation consistent | **NOT TESTED live** |
| **G** | Close/reopen while backend recovering → recovery continues | **PASS mechanically only** (20/20 harness) |
| **H** | ⌘Q → app **and** owned backend terminate | **PASS** |
| **I** | Relaunch after quit → normal authenticated startup | **PASS** |
| **J** | Reopen while backend unavailable → recovery card shows | **PASS** in 4 of 4 trials — but see Finding 2, it is not structural |

The window **comes back** in every case where the app is still running. The one
behavioural failure is D: the app does not restore the screen you were on.
Two defects are recorded below.

Per the brief's own rule — *"Do not claim actual Dock interaction passed unless
it was physically observed"* — every PASS that involves the Dock was a real
click on the `Vantage` tile through System Events, not a synthesised AppKit call.

---

## What was actually observed

### A — Close → Dock click restores the window — PASS

Close via the product's `Window ▸ Close`. The compiled `CGWindowList` helper
then shows **no** `layer==0` Vantage content window, while the process is still
alive. A physical Dock click brings a content window back at 900×552.

Caveat, stated honestly: the restored window is a **different window object**
(#703 `Voice Operator` → #775 `Home`). The user-visible requirement ("my window
comes back") is met; the stronger claim "the same window is restored" is not.

### B — Minimize → Dock click restores — PASS

⌘M succeeds (the menu item reports `enabled=false` and does nothing — a
separate cosmetic defect). After ⌘M, `AXMinimized=true` and the window is off
screen. A Dock click returns it to the same frame with `AXMinimized=false`, on
the **same** window object (#817).

### C — Hide → reactivate shows the window — PASS

`Vantage ▸ Hide` → window off screen, AX `visible=false`, `frontmost=false`.
Dock click → on screen, `visible=true`, `frontmost=true`, same window #817.

### D — ⌘W → reopen, previous state remains — **FAIL**

This is the case worth reading closely, because an earlier draft called it a
pass.

Reproduced exactly:

```
-- press Voice Operator (AX press on the sidebar row) --
  pref=voiceOperator
  #951 900x552 ON  'Voice Operator'
-- ⌘W --
  (no Vantage content window; process alive)
-- Dock reopen --
  pref=voiceOperator
  #962 900x552 ON  'Home'          <-- wrong screen
-- quit + relaunch (fresh process) --
  app=15650  pref=voiceOperator
  #968 900x552 ON  'Home'          <-- wrong screen
```

The preference is written correctly and survives. The window always comes back
on **Home**. So the "previous state remains" half of D fails, both across a
window close and across a full quit.

The earlier draft's PASS came from comparing a screenshot of **Home** to a
screenshot of **Home** — the harness had never managed to leave Home in the
first place, so "pixel-identical" was trivially true and meaningless.

### F — Close/reopen while streaming — NOT TESTED

Accessibility exposes no transcript or send controls for this app (the AX tree
is `AXGroup`, three `AXButton`s and `AXStaticText`), so a stream could not be
started and interrupted from the harness, and stopping the production backend
was forbidden. **No claim is made here.** It is not covered by the harnesses
either.

### G — Close/reopen while backend recovering — PASS mechanically only

Inducing a real crash on the installed backend was forbidden by the standing
constraint, so the live GUI path was not driven. The recovery state machine is
proven on the installed binary by `Vantage --verify-recovery`: **20/20, exit 0**
— crash detected, automatic restart, an intentional stop is *not* respawned,
bounded retry budget, adopted backend not supervised, nine connection states,
control policy, generation 0→1, at most one recovery task at a time. It ran on
an isolated port (57901) and an isolated home, never on 8765.

### H — ⌘Q terminates app and owned backend — PASS

Quit → app gone, backend gone, **0 listeners on 8765**, connection refused.
Re-confirmed on a clean launch (no `CLAUDE_PID` contamination).

### I — Relaunch → normal authenticated startup — PASS

Relaunch → app **15650**, backend **15653** as its **direct child**.

```
/health                    -> 200
identity.service           -> vantage-backend
identity.pid               -> 15653
identity.app_version       -> 0.2.0
identity.python            -> 3.11.18
identity.profile           -> ~/.jarvis-forge
identity.source_root       -> /Applications/Vantage.app/Contents/Resources
code.stale                 -> false
```

Data intact: 138 conversations; `SESS-9ceb64be77d1` still has
`message_count: 5`.

### J — Reopen while backend unavailable — PASS, 4 of 4 trials

Disconnect the backend through the product's own control, close the window,
click the Dock tile. In all four trials (three menu-Close, one ⌘W) the window
returned and the backend **stayed gone** — no listener, no `CONNECT_BEGIN` in
the trace. The recovery surface renders as designed.

It passes, but for an incidental reason — see Finding 2.

---

## Defects

### 1. The screen you were on is never restored (fails D)

`NavigationHistory` saves the last destination to `UserDefaults` under
`vantage.nav.lastDestination` and initialises itself from it. But the root view
holds `@State private var selection: NavItem = .home` and **nothing ever seeds
it from the saved history**. Every launch — new process or reopened window —
therefore shows Home regardless of the saved value.

Observed with the pref at `voiceOperator` while the window title is `Home`, in
both the reopen path and the cold-relaunch path.

Fix: initialise `selection` from `NavigationHistory.shared.current`, and stop
the first `navigate` from being dropped by the `location == current` guard.

### 2. Test J passes by accident, not by design

`BackendManager.connect()` is guarded only by `intentionalStop`, which crash
supervision sets and clears around its own spawn. There is **no latch for "the
person pressed Disconnect"**, so any `connect()` with the port free will spawn
a backend.

In three of four trials this never matters, because closing the window usually
leaves the `NSWindow` object alive (hidden), so `ContentView.task` does not
re-run. But in one run the close genuinely destroyed the content window; the
Dock reopen built a new window **and respawned the backend** (pid 14259, parent
= the app, contamination absent, trace
`CONNECT_BEGIN → BACKEND_START_REQUESTED → BACKEND_PROCESS_STARTED`).

So "Disconnect stays disconnected across a reopen" is an informal AppKit
behaviour, not a guarantee. Recommended: an explicit `userDisconnected` flag
cleared only by a manual Start/Connect.

### 3. Minor — `Window ▸ Minimize` is disabled

The menu item reports `enabled=false` and does nothing, while ⌘M works. Worth a
look, but it did not block any test.

---

## Why the first numbers were wrong

Three measurement faults invalidated the first draft, and each is worth
remembering because all three *looked* like product behaviour:

1. **`CGWindowListCopyWindowInfo` under JXA returns `count=undefined`** for this
   app — not an array. Every "0 on-screen windows" / "1 on-screen window"
   reading built on it was meaningless. Replaced with a compiled Swift helper.
2. **`Window ▸ Minimize` reported `enabled=false` and did nothing.** A real ⌘M
   via `CGEvent` (virtualKey 46) produced the genuine `AXMinimized=true`.
3. **`Window ▸ Close` silently no-op'd whenever Vantage was not frontmost**, and
   its output was being discarded, so the close appeared to succeed. ⌘W is
   deterministic.

And one fourth, which mattered most for D: a synthetic mouse click on a sidebar
row only produced hover, so navigation looked broken. An
`AXUIElementPerformAction(kAXPressAction)` on the row **does** navigate — the
preference cycles `smartfiles → voiceOperator → home → voiceOperator`. Once
navigation worked, D could finally be measured, and it failed.

Contamination was the fifth trap: backends spawned from tooling inherit
`CLAUDE_PID` / `XPC_SERVICE_NAME` and reparent to PID 1 when the shell exits
(`run.py` installs no guardian without `JARVIS_GUARDIAN_PID`), which read as
"backend respawns" and "orphan after quit". H, I and J were re-run with
`env -u CLAUDE_PID -u XPC_SERVICE_NAME -u CLAUDE_CODE_ENTRYPOINT open -a
/Applications/Vantage.app` and verified clean. The production backend was never
stopped for testing.

---

## What was not done

- **F** was not driven live at all.
- **G**'s live GUI path was not exercised; only the state machine by harness.
- Test **A**'s window-identity question (same object vs. rebuilt) is reported as
  observed rather than asserted as a requirement.

## State left behind

App **15650**, backend **15653** as its direct child, `/health` **200**, identity
as recorded under I, 138 conversations intact. One content window (#968,
900×552 at 226,137, on screen, title `Home` per Finding 1, not minimized). No
files, databases or profiles were deleted; nothing was rebuilt or reinstalled.