# C7 live autonomous mission evidence (V34)

Date: 2026-12-02. Real run through `run_mission_from_goal` against LM Studio, a
disposable multi-file project, and an immutable acceptance spec written first.

## Setup
- Project: `/tmp/c7-mission/proj` — `pkg/stats.py`, `pkg/percentiles.py`,
  `pkg/report.py`, each a stub raising `NotImplementedError`, plus
  `tests/test_acceptance.py` (the immutable spec, written before the run).
- Acceptance spec SHA-256 (unchanged before and after the mission):
  `3168789bc811622c722966d4687861bfca6ec6d98b20b5befd1dc75656579df5`.
- Call: `run_mission_from_goal(GOAL, "/tmp/c7-mission/proj", team=..., max_tasks=6,
  budget=900.0)` — default planner (`ModelRouter().complete_json`) and default
  worker (`LocalCoder`), over the real HTTP path to LM Studio on `127.0.0.1:1234`.

## Goal (ordinary language, not a hand-built graph)
"Implement the tiny Python statistics package in /tmp/c7-mission/proj:
implement mean() in pkg/stats.py and median() in pkg/percentiles.py as
independent pieces of work, then implement summary() in pkg/report.py, which
must use both mean and median, so it can only be done after both. Do not modify
README.md, tests/test_acceptance.py, pkg/__init__.py…"

## Result — final attempt: ok=true, stage="done"
- 3 tasks, 2 dependency edges (`summary_impl → {mean_impl, median_impl}`), each
  task owning exactly one distinct file.
- Per-task worktrees: `proj-wt-proj-2e751885` (percentiles), `…-26138c87`
  (report), `…-16dabe3f` (stats) — one worktree per task.
- **Measured overlap: 3.533 s** between `mean_impl` and `median_impl`;
  `peak_concurrent=2`. `summary_impl` started 0.114 ms after both finished —
  dependency order held.
- Acceptance spec sha256 before == after; all three diffs applied cleanly; both
  a detached worktree at HEAD and the project pass **5 passed**.

## Honest failure history (four attempts before success)
| # | Model | Stage | What happened |
|---|---|---|---|
| 1 | mist-8b | plan | LM Studio 400 "terminated" — cold-load abort (58.5 s) |
| 2 | mist-8b | run | t1 COMPLETED, t2 FAILED (reply unparseable), t3 BLOCKED; bounded repair exercised (`edit→test→repair` stopped honestly at "model error") |
| 3 | mist-8b | run | both independent tasks failed the same format parse; t3 BLOCKED |
| 4 | mist-8b | run | t1 COMPLETED, t2 FAILED parse, t3 BLOCKED |
| **5** | **qwen3.5-9b-heretic** | **done** | **all 3 COMPLETED, spec 5/5** |

**Root cause of 2–4:** mist-8b intermittently emitted `--- END FILE ---`
instead of the required `=== END FILE ===` (3 of 8 sampled replies). `LocalCoder`
correctly refuses the malformed closer — an honest model-format failure, not a
seam defect. `qwen3.5-9b-heretic` emitted the exact closer 4/4 and is the model
the repo's own `test_three_worker_mission_p9.py` already pins.

## Honest limitations
- Worker *overlap* is a real measurement this run (3.533 s), not the earlier
  Campaign-4 12.2 s figure.
- The worktree edits were verified by re-applying each diff to a detached tree at
  HEAD and to the project; the project itself kept its baseline commit.
- A one-line delimiter tolerance in `LocalCoder._FILE_BLOCK_RE` would likely make
  mist-8b usable, but that is a source change outside the mission scope and was
  not made; re-run with qwen is the recorded path.
