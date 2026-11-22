# V28.1 — Integration Contracts

The frozen interfaces the lead owns. Workers build against these; nobody else
edits the files that define them.

## Ownership map

Shared files are lead-owned. A worker that needs one of these asks; it does not
edit it.

| File | Owner | Why shared |
|---|---|---|
| `jarvis/tools/__init__.py` | lead | One registry; concurrent edits corrupt it |
| `jarvis/api/app.py` | lead | Central route registration |
| `jarvis/core/planner.py` | lead | Every sentence routes through it |
| `macos/Vantage/Sources/ContentView.swift` | lead | Root navigation |
| `macos/Vantage/Sources/APIClient/APIClient.swift` + `APIModels.swift` | lead | One client, one model set |
| `macos/Vantage/assemble_app.sh` | lead | Packaging |

Everything else is someone's exclusive module. Overlap is a bug in the plan, not
a merge conflict to resolve later.

## New tool surface (registered, 205 tools total)

```python
# jarvis/tools/files_ops.py — registered in tools/__init__.py
archive(ctx, paths, destination)        # risk 2, confirm — reopens and verifies entries
trash(ctx, path)                        # risk 3, confirm — reversible, manifest-backed
restore_from_trash(ctx, name)           # risk 2 — verifies stored sha256
preview_operation(ctx, operation, ...)  # risk 0 — changes nothing
```

`trash` is a workspace-scoped `.trash/` with a JSON manifest, not the OS trash.
That is deliberate: restore semantics stay controllable and testable, and the
manifest is the evidence that a restore is correct rather than assumed.

## Mission execution contract

`/missions/{id}/run` accepts:

```json
{"parallel": true, "max_concurrent": 4}
```

Default is sequential. Sequential is unchanged for every existing caller.

Terminal-state rules the parallel path must preserve:

| What happened | Mission settles |
|---|---|
| Tool refused before execution (policy, lease, unknown tool) | `blocked` |
| Tool ran and failed | `failed` |
| Gate raised an exception | `failed`, by name — never left `running` |
| Cancelled mid-run | `cancelled`; queued steps never start |
| All steps done, conditions met | `completed` |

Measured on three independent `browser_open` steps: 2.947 s sequential vs
0.682 s parallel. A dependent chain (s0→s1→s2) still runs in order under
`parallel: true`.

## Native view contracts

Every new view follows the `AdvancedFeaturesSettings.swift` shape: a Codable
model, an `@MainActor ObservableObject` whose I/O is **injected closures**, and a
view that takes `@ObservedObject`. The lead wires `APIClient` at the call site.

This is what lets a view compile and be reviewed before its endpoint exists, and
what keeps networking in one place.

## What is deliberately NOT done

- **Bundled browser runtime**: awaiting a measured packaging decision. The app
  currently states the capability is absent rather than offering `pip install`.
- **Desktop executor targeting fix**: `inspect`/`read_element` fall back to the
  frontmost application when given a selector they do not recognise, instead of
  refusing. Fixing it needs a Swift rebuild, which changes the CDHash and may
  drop the TCC grant — the lead reports it rather than silently breaking a
  working desktop capability. See `docs/v281_gap_status.md`.