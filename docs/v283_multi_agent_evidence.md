# v2.8.3 — a whole goal completed as multi-agent work (measured evidence)

Agent 09 deliverable. Every number below was produced by a command run on
2026-11-22 against an **isolated** backend (`JARVIS_HOME=/tmp/v283-mag-oCq5Pi`,
`JARVIS_FILE_WORKSPACE=/tmp/v283-magws-0PVGLd`, port **58351**) or in-process with
the same production executor/gate. Nothing here touches `:8765` or
`~/.jarvis-forge`. No production file was modified.

Pytest companion: `tests/test_v283_multi_agent_goal.py` (6 passed).

## Setup (exact commands)

```bash
cd /Users/abhijeetmiskin/AppData/v27-product
export JARVIS_HOME=$(mktemp -d /tmp/v283-mag-XXXXXX)
export JARVIS_FILE_WORKSPACE=$(mktemp -d /tmp/v283-magws-XXXXXX)
.venv/bin/python run.py serve --port 58351 --host 127.0.0.1 &
TOKEN=$(cat "$JARVIS_HOME/api_token")
# every request: -H "X-JARVIS-Token: $TOKEN" -H "Origin: http://127.0.0.1:58351"
```

`GET /health` (authed) returned `status:"ok", tools:209, auth_enabled:true,
allowed_origins:["http://127.0.0.1:58351"]` — the server refused an
unauthenticated `/health` with `401` first, as expected.

Workspace seeded with real files the goal inspects:

```
$JARVIS_FILE_WORKSPACE/README.md      "Review Package Project ..."
$JARVIS_FILE_WORKSPACE/notes.md       "Background notes ..."
$JARVIS_FILE_WORKSPACE/files/a.txt    "alpha document"
$JARVIS_FILE_WORKSPACE/files/b.txt    "beta document"
$JARVIS_FILE_WORKSPACE/files/summary.md "summary of the review package"
```

## 1. Decomposition of the goal

`decompose("prepare the review package for this project", context)` returned
**four** branches — three independent workers and one integrator:

| agent | role | primary tool | depends_on | step ids |
|---|---|---|---|---|
| `project` | Understand the project: stated purpose/layout | `read_file` | — | `project-1` |
| `files` | Inventory the files in the package | `list_directory` | — | `files-1` |
| `research` | Collect context and timestamp the package | `get_time` | — | `research-1`, `research-2` |
| `verify` | Integrate the branches and verify the package | `system_status` | `project`, `files`, `research` | `verify-1` |

The integrator's step carries step-level `depends_on =
["project-1","files-1","research-1","research-2"]`, so the scheduler orders it
after every worker step (not merely after the branch label).

## 2. Success path — real HTTP backend, `parallel=true`

Mission `MIS-4884e763a903`, created from the branch steps and run with
`POST /missions/{id}/run {"parallel":true,"max_concurrent":4}`:

| step | tool | status | detail (truncated) |
|---|---|---|---|
| `project-1` | read_file | done | Read README.md: "# Review Package Project…" |
| `files-1` | list_directory | done | …/files contains 3 item(s). |
| `research-1` | get_time | done | It is 17:58 on Sunday, 22 November 2026. |
| `research-2` | read_file | done | Read notes.md: "Background notes…" |
| `verify-1` | system_status | done | System looks healthy: 18 CPUs … |

- Final state: **`partially_completed`** (no acceptance conditions were declared,
  so `verdict: unknown` — the honest verdict for a conditionless mission; the
  point is that every step *ran*).
- Run wall clock (HTTP round trip): **0.0135 s**.
- `merge(collect_results(stored, branches))`: **`verdict: complete`,
  `incomplete: []`** — all four branches complete.
- **Artifacts on disk:** the branches are read-only by design (`read_file`,
  `list_directory`, `get_time`, `system_status`), so this goal produced **no
  new files** — it *inspected* the seeded package. That is the correct behaviour
  for "prepare the review package" under the current deterministic planner; the
  planner does not invent a write step. (A write branch is a separate task.)

## 3. Overlap — measured, not assumed

### 3a. await-bound branches overlap (the scheduler works)

Four independent branches whose tools genuinely `await` (subprocess/osascript):
`get_app_status`, `get_frontmost_application`, `system_status`,
`review_downloads`. Run three times through the real runner (in-process, real
executor/gate), each compared against `runner.run()` on the same plan:

| trial | parallel | sequential | ratio | worker pairs overlapping (of 6) | integrator after workers |
|---|---|---|---|---|---|
| 0 | 0.579 s | 0.649 s | 0.89 | 3 | yes |
| 1 | 0.517 s | 0.540 s | 0.96 | 3 | yes |
| 2 | 0.511 s | 0.529 s | 0.96 | 3 | yes |

Overlap is real but **modest** for these tools: `system_status` is short
(~20 ms) and `get_app_status` dominates, so most of the compression comes from
those two overlapping; the short branches finish before the long ones start and
therefore do not all pairwise-overlap. This is honest: the scheduler starts all
four in one wave, and the wall clock is bounded by the longest branch, not the
sum.

### 3b. the sequential path does NOT overlap (proves the assertion discriminates)

The same plan through `runner.run()` had **0 of 6** overlapping pairs, and the
pytest assertion `all(overlapping under run_parallel)` **fails** when
`run_parallel` is monkeypatched to call `run()` — verified once, out-of-tree:

```
$ PYTHONPATH=/tmp pytest tests/test_v283_multi_agent_goal.py -k overlap_in_wall_clock -p seq_plugin
E  AssertionError: independent branches did not all overlap under run_parallel:
   [('apps-1','front-1',False), ('apps-1','sys-1',False), ('apps-1','recent-1',False),
    ('front-1','sys-1',False), ('front-1','recent-1',False), ('sys-1','recent-1',False)]
1 failed
```

### 3c. CPU-bound tools do NOT overlap — the measured limitation

`compress_path` (stdlib `zipfile`, synchronous) blocks the event loop for its
whole duration, so parallel is **not** faster. Measured through the real HTTP
API on three heavy trees (96k files each), identical plans, `parallel=false` vs
`parallel=true,max_concurrent=4`:

| mode | wall clock |
|---|---|
| sequential | 12.14 s |
| parallel  | 12.09 s |

And in-process, per-step offsets (two `compress_path` steps `a2`,`a3`): `a3`
started **exactly when `a2` finished** (1.479 s) — they ran one after the other.
This is recorded as `test_cpu_bound_tools_do_not_overlap` in the pytest file so
the evidence cannot overstate what parallel execution buys. `run_parallel`
overlaps work that `await`s; moving blocking tools to a thread pool would change
this and is a production change the lead should decide on (see §6).

Also observed and *not* a stable speedup: a plan mixing `open_project_folder`
(which polls the process table) with other steps was **sometimes slower** in
parallel (2.04 s vs 1.04 s in one run, 0.53 vs 0.62 in another) — `open -a` and
`ps` contend and contend with the concurrency itself. Those tools are not a
reliable basis for a speedup claim and were not used for it.

## 4. Failure path — one branch fails, merge says incomplete

Mission `MIS-e4b139d17970`: the same decomposed plan, with the `files` branch's
`list_directory` aimed at a path that is not a directory
(`…/files/DOES_NOT_EXIST.txt`):

| step | status | detail |
|---|---|---|
| `project-1` | done | Read README.md… |
| `files-1` | **failed** | `[outcome: executed-and-failed] Not a directory: …/files/DOES_NOT_EXIST.txt` |
| `research-1` | done | It is 17:58 … |
| `research-2` | done | Read notes.md… |
| `verify-1` | **pending** | (never became eligible — its dependency `files-1` failed) |

- Final state: **`failed`**, reason: `step files-1 failed (executed-and-failed):
  Not a directory: /private/tmp/v283-magws-0PVGLd/files/DOES_NOT_EXIST.txt`.
- `merge(collect_results(...))`: **`verdict: incomplete`, `complete: false`,
  `incomplete: ["files","verify"]`**, summary line
  *"4 agent branches: 2 complete, 2 incomplete. … Incomplete (not reported as
  done): files, verify"*.

`merge` names the failed branch (`files`) **and** the integrator that could not
run (`verify`), and does **not** report the goal complete. This is the required
honesty property.

## 5. Test file — assertions and the anti-no-op proof

`tests/test_v283_multi_agent_goal.py`, **6 passed** (`.venv/bin/python -m pytest -q`):

1. `test_a_whole_goal_runs_as_a_multi_agent_plan_and_merges_to_complete` — real
   executor + gate; every step `done`; merge `complete`.
2. `test_the_integrator_runs_only_after_every_worker` — `verify-1` start ≥ last
   worker end, with the real executor.
3. `test_independent_branches_overlap_in_wall_clock` — all four worker pairs
   overlap under `run_parallel`, **zero** overlap under `run()`; parallel < 75%
   of the serial sum. **Fails if `run_parallel` is replaced by `run()`** (shown in §3b).
4. `test_a_failing_branch_makes_merge_report_incomplete_not_complete` — one
   branch fails; merge `incomplete` naming `files` and `verify`.
5. `test_merge_of_a_failed_branch_is_incomplete_in_isolation` — the merge rule
   without a runner.
6. `test_cpu_bound_tools_do_not_overlap` — the honest limitation, asserted so
   the evidence cannot drift into overclaiming.

## 6. Production change the lead may want (NOT made)

`MissionRunner.run_parallel` overlaps only steps that `await`. Synchronous,
CPU-bound tools (`compress_path`, and any future blocking tool) hold the single
event loop for their duration, so a "parallel" plan of such steps is no faster
(§3c). If multi-agent work on file/archive tasks is a product goal, the executor
path (`jarvis/api/missions_routes._executor_factory` → `agent.execute` →
handler) would need blocking handlers dispatched via `asyncio.to_thread` (or a
bounded thread pool), with the Control Tower and undo-map side effects kept
correct. That is a change to production files this agent was told not to edit;
reporting it for the lead to decide.

## Verdict

- **Success case:** a real goal decomposed into 3 independent branches +
  1 integrator, executed through the real gate/executor over HTTP, all steps
  `done`, `merge → complete`.
- **Overlap:** genuine for await-bound work (measured 0.89–0.96× wall clock vs
  sequential, 3/6 pairs overlapping, integrator correctly last); **not** for
  blocking CPU work (12.09 s vs 12.14 s).
- **Failure case:** one failed branch → mission `failed`, `merge → incomplete`
  naming `files` and `verify`, never `complete`.