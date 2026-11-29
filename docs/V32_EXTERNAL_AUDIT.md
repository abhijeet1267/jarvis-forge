# V32 Wave 0 — external audit and Vantage readiness

**External reference:** `github.com/ankitjha67/JARVIS` at commit
`5c5b34d14e17df7fbd2eb1c32df609f570d71a2d`, read-only checkout at
`/tmp/v32ref/ref`. Source inspection only — not executed, no dependency
environment installed.

**License gate: FAILED for code reuse.** The README carries an MIT badge and a
`## License` section reading "MIT", but there is **no LICENSE file** in the
repository and **no `license` field** in `pyproject.toml`. An assertion without
the license text and without a copyright holder is not a grant. Nothing from
that repository may be copied; every concept below is independently
implemented or rejected.

## What the reference actually ships

Real and competent: a **policy engine** (T0–T3 tiers plus taint, session grants,
sensitive-path flags, and re-validation when a file target changes mid-approval);
**231 tool registrations**; a **doctor** whose effectful checks do a real
round-trip (key-store write/read/delete, clipboard write-and-restore, shell
`echo`, hotkey register/release); a **background task runner** with SQLite
persistence, checkpoint/resume and interrupted-task recovery; a real
**clipboard** store with FTS5; a frameless **pywebview HUD** with Carbon/Windows
global hotkeys.

## What is advertised but unreachable — the important finding

Three marquee modules are instantiated and **never called from anywhere**:

| Module | Reality |
|---|---|
| `model_ladder.py` | `select_tier` / `should_escalate` / `record_outcome` appear only in their own file. Escalation is regex heuristics, never observed failure. No tests. |
| `outcome_verify.py` | **Never called.** Worse: every degraded path returns `verified=True` — no verifier (`:197`), timeout (`:183`), verifier raised (`:186`) — at confidence 0.1–0.2. |
| `confirmation.py` / `UndoStack` | `should_confirm` never called; `UndoStack.push()` never called, so `undo_last` always answers "Nothing to undo". |

Also: the workflow recorder is manual (nothing auto-captures executed calls),
in-memory, and lost on restart; routine condition monitors are a YES/NO prompt
with expression conditions explicitly unsupported; `timer_cancel` pops the dict
but does not cancel the asyncio task, so the timer still fires.

`FEATURE_IDEAS.md` is candid that 84 ideas are unbuilt.

## Cross-check against Vantage

| Area | Reference | Vantage today |
|---|---|---|
| Command HUD + global summon | frameless pywebview window, Carbon hotkey | **COMPLETE** — `AnywherePaletteView` (645 lines), `AnywhereController` NSPanel, real `RegisterEventHotKey` (⌥Space, rebindable), registered at launch |
| Menu bar | tray icon | **COMPLETE** (minimal) — `NSStatusItem`: summon, open, recent commands, quit |
| Doctor | 18 checks, real round-trips | **PARTIAL** — `/health`, `/health/identity`, `/doctor/inspect` (project-scoped), backend recovery card. No app-wide system/permission/provider doctor |
| Policy / approval | T0–T3 + taint, re-validated | **COMPLETE** — risk levels 0–4, confirmations, leases, self-approval guard |
| Model routing | heuristic ladder, unreachable | **PARTIAL** — provider registry + role table + fallbacks, but chat only ever routes to the `general` role; no empirical escalation |
| Outcome verification | **fail-open, never called** | **COMPLETE and fail-closed** — unknown kind ⇒ `None` ⇒ UNKNOWN; observer error ⇒ `"unknown"`. Now pinned by tests |
| Workflow recording | manual, in-memory | **COMPLETE** — `recorder.py` records typed semantic steps, refuses secrets, saves as a mission, runs through the gated executor |
| Undo | surface only, never populated | **COMPLETE for files** — content-addressed pre-images, hash re-checked, refuses if the file changed since |
| Clipboard | real store, but duplicated | **PARTIAL** — read/write tools exist; no history workspace |
| Screenshots | real, tagged | **COMPLETE as tools** — `take_screenshot`, `capture_screen`; no browser |
| Android | WebSocket chat + voice only | **MORE COMPLETE** — pinned TLS, scoped sessions, mission receipts, device outbox |

## Decisions this forces

1. **Do not build an adaptive model ladder the way the reference has one.** Its
   escalation is guessed from reply shape, not observed failure, and is dead
   code. If Vantage gets escalation it must be driven by *observed* signals —
   invalid structured output, verifier failure, provider error — and must
   actually be on the request path.
2. **Do not port the HUD.** Vantage already has a better one (native NSPanel,
   real hotkey, universal search). Improve it if anything; do not rebuild.
3. **Do not port the undo stack or workflow recorder.** Vantage's are wired and
   verified; the reference's are not.
4. **The genuinely valuable gap is Doctor** — the reference's best idea, and
   Vantage is PARTIAL there.
5. **Second real gap: clipboard history workspace** — reference has a store,
   Vantage has only read/write.
6. **Rejected outright:** the fail-open verification convention (§99 forbids it),
   the dead-code pattern, the in-memory workflow store, and the non-cancelling
   timer.

## Remaining uncertainty

The audit is source inspection plus the reference's own CI configuration; its
tests were not executed here, and its Windows-only paths were not exercised at
all. Nothing above should be read as "tested the reference project".