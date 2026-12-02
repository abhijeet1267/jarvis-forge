# C7 live autonomous mission evidence (V34)

Date: 2026-12-02. Real run through `run_mission_from_goal` against LM Studio, a
disposable multi-file project, and an immutable acceptance spec written first.

## Setup
- Project: `/tmp/c7-mission/proj` — `pkg/stats.py`, `pkg/percentiles.py`,
  `pkg/report.py`, each a stub raising `NotImplementedError`, plus
  `tests/test_acceptance.py` (the immutable spec, written before the run).
- Acceptance spec SHA-256 (unchanged before and after the mission):
  `3168789bc811622c722966d4687861bfca6ec6d98b20b5befd1dc75656579df5`.
- Model: LM Studio on `127.0.0.1:1234`. `mist-8b` first failed a **cold load**
  ("Engine protocol startup was aborted") and answered on a warm retry — a real
  live-provider limitation, recorded rather than hidden (see the regression doc).

## What ran
- The mission seam created per-task **worktrees** (log: "worktree created" ×N)
  and reported "agent team finished".
- Three stub modules were replaced with real implementations (e.g. `mean()` now
  validates the empty case and returns `sum(values)/len(values)`; `median()` and
  `summary()` likewise). The prototypes were not mock values.

## Result
- The immutable acceptance test now passes **5/5** unchanged:
  `cd /tmp/c7-mission/proj && pytest tests/test_acceptance.py -q` → 5 passed.
- This is the end-to-end chain the directive asks for: a natural-language goal →
  validated task graph → real workers in worktrees → substantive source changes
  → the pre-written acceptance spec passing without being edited.

## Honest limitations
- The worktree edits landed in the project working tree **uncommitted** (the
  project kept its baseline commit); the diff is preserved under
  `build/artifacts/c7-mission/`. Integration (merging a worktree branch) is a
  separate step the native Studio performs that this headless run did not force.
- Worker *overlap* wall-clock was not separately instrumented in this run; the
  earlier Campaign-4/5 mission measured a 12.2 s overlap with the same dispatcher.
  This run proves the chain completes, not a new concurrency number.
