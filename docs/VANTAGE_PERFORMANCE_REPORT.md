# Vantage performance report — 2026-12-04

Measured numbers only. Each row states what was measured, with what, and when.
Anything not measured is labelled NOT MEASURED — never estimated into a table.

## How these were taken

- In-process numbers use `fastapi.testclient.TestClient` against the real app on
  this checkout (`JARVIS_HOME=$(mktemp -d)`), 15–30 requests each, warm then
  sorted. TestClient bypasses the socket, so these are handler cost, not network.
- Live numbers are `curl` against the running packaged backend on
  `127.0.0.1:8765`.
- Full test suite: `JARVIS_HOME=$(mktemp -d) .venv/bin/python -m pytest -q
  -p no:cacheprovider tests/` — see the acceptance report for the pass/skip count.

## Measured

| What | Value | Conditions |
|---|---|---|
| `GET /health` (in-process handler) | p50 **1.2 ms**, p95 **1.6 ms** | 20 warm requests; authenticated route returns 401 in this probe, which is itself the cost measured |
| `GET /health` (live, packaged) | 1.5–2.1 ms | 5 curl samples against `127.0.0.1:8765` |
| `GET /health/identity` (in-process) | p50 **4.4 ms**, max 101.5 ms | 15 requests; the one 101 ms sample is a cold first call |
| `GET /ai/selection` (in-process, unauth) | p50 1.2 ms | 15 requests |
| `companion.status()` | ~0.0 ms | module-level liveness check, not a network probe |
| Native release build | **47–50 s** cold, ~0.1 s incremental | `swift build --package-path macos/Vantage -c release` on this machine |

## Cold-start and long-running paths

| What | Value | Conditions |
|---|---|---|
| Local model completion (LM Studio `:1234`) | real completion returned in the prior campaign; model `mist-8b` | see `VANTAGE_INTEGRATION_MATRIX.md` |
| Live coding worker fixing a real bug end-to-end | **9.92 s** | `test_the_default_worker_finds_and_fixes_a_real_bug`, model `mist-8b` |
| Planner producing a 3-task DAG | `plan ok: True` under the production profile | dependent on the model; not a fixed number |

## NOT MEASURED (and why)

- **End-to-end feature latency through the packaged app UI.** A production
  instance is running and must not be disturbed by scripted UI drives. The
  in-process handler costs above are the closest honest proxy.
- **Peak memory / CPU under sustained load.** No load harness was run this
  campaign. The route handlers are O(1)-ish and the team concurrency is capped at
  4, but that is a design statement, not a measurement.
- **A comparative before/after on the fixes.** The cancel-loop fix adds one dict
  read per action step; the diff-apply fix shells out to `git apply --numstat`
  once per patch. Neither was benchmarked against the old code because the old
  code was wrong (unsafe) — a speed comparison would measure a defect.

## Structural performance notes (design, not measurement)

- The team runs at most `MAX_TEAM_CONCURRENCY = 4` workers over at most
  `MAX_TEAM_TASKS = 6` tasks; the native steppers match those caps, so the UI
  cannot request a concurrency the backend will silently clamp.
- CPU-bound mission steps go through a handler-suspension check
  (`_handler_never_suspends`, `_may_run_off_loop`) before `asyncio.to_thread`, so
  the event loop is not blocked by work that does not yield.
- `/health` is deliberately cheap: it reads settings and a cached liveness flag;
  it does not make outbound calls on the request path.
