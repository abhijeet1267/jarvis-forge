# Real multi-worker mission: evidence

**Date:** 2026-11-30
**Base commit:** `15a78f986f295752d02aab8fa883949af0b31f86` (`Connect the local coder to the production dispatcher`)
**Test:** `tests/test_real_multiworker_mission.py`
**Command run:**

```bash
.venv/bin/python -m pytest tests/test_real_multiworker_mission.py -q -p no:cacheprovider -s
```

**Result:** `1 passed` (two consecutive runs). Exit code 0.

This is the first evidence that `AgentTeam` runs a genuine multi-worker mission
with **two real local models** whose execution actually overlaps. Every earlier
overlap proof injected a fake `asyncio.sleep` worker; here `worker=None`, so
each task is driven through the production path:

`AgentTeam.run(..., worker=None)` -> `_default_worker` -> `_try_local_coder` ->
`LocalCoder.plan_and_edit` -> LM Studio chat completion on `127.0.0.1:1234`
(selected model: `mist-8b`).

## Environment

- Local model server: LM Studio, OpenAI-compatible, `http://127.0.0.1:1234/v1`
- Selected model (auto-discovered): `mist-8b` (8 models listed, embedding excluded)
- `LocalCoder.available()` -> `(True, "http://127.0.0.1:1234/v1 reachable; selected mist-8b (discovered) from 8 listed model(s)")`

## Mission shape

A disposable git repo under a pytest `tmp_path`, committed as the baseline,
with two independent bugs and two independent fixes:

| task id    | writes        | depends_on           | goal                                   |
|------------|---------------|----------------------|----------------------------------------|
| `fix_math` | `mathx.py`    | —                    | `add()` subtracts; must return `a + b`  |
| `fix_str`  | `strx.py`     | —                    | `reverse()` returns `s`; must reverse   |
| `combine`  | `summary.txt` | `fix_math`, `fix_str`| one-line summary of both fixes          |

`max_concurrent=2`. The two roots (`fix_math`, `fix_str`) are what must overlap;
`combine` is the dependency-order proof.

## The real numbers (second run, verbatim from the run)

```
peak_concurrent = 2
reported overlaps = [{'a': 'fix_math', 'b': 'fix_str', 'seconds': 0.818892}]
math interval = [252249.153, 252250.001] (0.848s)
str  interval = [252249.156, 252249.975] (0.819s)
overlap lo=252249.156 hi=252249.975 => < overlap=YES (0.819s shared)
combine start = 252250.001298, max(fix finishes) = 252250.001, state = COMPLETED
```

`start`/`finish` are `time.monotonic()` seconds (absolute clocks, truncated in
the printout; differences are exact).

- **peak_concurrent = 2** — two worker slots were held at once.
- **Interval intersection:** `max(starts) = 252249.156`,
  `min(finishes) = 252249.975`, and `252249.156 < 252249.975`, so the two tasks
  were simultaneously live for **0.819 s** — ~97% of each task's own duration
  (0.848 s and 0.819 s).
- **Dependent ordering:** `combine` started at `252250.001298`, which is after
  `max(fix finishes) = 252250.001` (by ~0.3 ms). The third task did **not**
  begin before both prerequisites completed; it then completed itself.

First run (separate process) reproduced the same shape: `peak_concurrent = 2`,
`math=[252237.153, 252238.001]`, `str=[252237.155, 252237.977]` — an overlap of
~0.82 s. The measurement is reproducible, not a one-off.

## The two diffs (collected by real `git diff` from each task's worktree)

**fix_math** (`mathx.py`):

```diff
diff --git a/mathx.py b/mathx.py
index 12ee743..4693ad3 100644
--- a/mathx.py
+++ b/mathx.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a - b
+    return a + b
```

**fix_str** (`strx.py`):

```diff
diff --git a/strx.py b/strx.py
index 79cafd3..43d5f72 100644
--- a/strx.py
+++ b/strx.py
@@ -1,2 +1,2 @@
 def reverse(s):
-    return s
+    return s[::-1]
```

Both are the correct fix (not merely "a change"): `a - b` -> `a + b`, and
`s` -> `s[::-1]`. The test asserts the tokens `a + b` and `s[::-1]` respectively.

## Isolation

The test snapshots `mathx.py` and `strx.py` before the run and asserts they are
**byte-identical** afterwards. The edits landed only in each task's git worktree
(created by `jarvis.coding.worktrees.create_worktree`); the source project was
never written to. PASS.

## Honest concurrency verdict

The two local-model calls genuinely ran concurrently — they were **not** queued.
The decisive evidence is the wall-clock, not only the counter: two tasks whose
individual durations are 0.848 s and 0.819 s shared 0.819 s of live interval and
the **whole mission of the two roots finished in ~0.85 s wall**. Serial,
queued inference would have cost the sum (~1.67 s) and produced zero shared
interval, with the second task's `start` landing at the first task's `finish`.
Instead the second task started **3 ms after** the first (`start` 252249.153 vs
252249.156) and both `finish` within ~26 ms of each other. That pattern — near-
simultaneous starts, near-simultaneous finishes, near-full interval overlap, and
total wall equal to one task rather than two — is what concurrent execution
looks like. It is consistent with the independent measurement that LM Studio
serves two overlapping requests in the time of one.

Scope of the claim: this proves the **dispatcher** (`AgentTeam`, `worker=None`,
`max_concurrent=2`) holds two real worker slots simultaneously and that the
underlying local-model inference actually proceeds in parallel through it. Each
`_try_local_coder` call runs `plan_and_edit` on an `asyncio.to_thread` worker
thread, so the two HTTP chat completions are in flight at once and the server
processes both. What this does **not** claim: that the model server scales to
arbitrary concurrency (only 2 were exercised), or that GPU inference is truly
parallel rather than fast-interleaved — the wall-clock shows the *calls* overlap
end-to-end, which is the property the mission needs.