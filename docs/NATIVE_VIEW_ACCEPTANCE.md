# Native view-layer acceptance — now automatable (2026-12-02)

Previously classified "BLOCKED_EXTERNAL (owner GUI session)". That was wrong for
the view layer: `macos/Vantage/IntegrationHarness/` compiles the real SwiftUI
Sources (excluding VantageApp.swift's @main) and renders views to PNG with NO
backend and NO owner GUI session.

Blocker that was masking this: the main-window scene id lived in VantageApp.swift,
which the harness excludes, so every harness referencing it failed to compile
("cannot find VantageApp in scope"). Fixed by moving it to `MainWindowScene` in
MainWindowRegistry.swift (commit f6deb68). Now:

- `run_view_offscreen_render.sh devices` → 2200x1520 PNG (rendered)
- `run_home_render.sh` → 2360x2000 PNG (rendered)
- `swift build --package-path macos/Vantage` → Build complete

So native **view-rendering** acceptance is executable headlessly. What still
needs a real GUI/owner:
- Live interaction (clicking, typing into the running app) — offscreen render
  proves the views draw, not that interactions dispatch.
- Microphone/Speech (permission grants), live AI Studio/ActionMesh auth (scoped
  credentials), installing the candidate (owner digest approval).

Evidence: build/artifacts/native-render/off-home.png, off-devices.png.
