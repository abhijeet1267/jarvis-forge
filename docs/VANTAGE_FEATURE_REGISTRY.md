# Vantage feature registry — 2026-12-04

Every advertised feature, what implements it, and how it was verified. Status
follows the audit's strict vocabulary: **VERIFIED** = exercised end-to-end with
real execution, **PARTIAL** = works with a stated limit, **BLOCKED** = an
external prerequisite is absent, **ABSENT** = not implemented.

Tool and agent counts below come from the registry census executed this date
(`/tmp/vantage_registry_audit.py`, read-only, isolated `JARVIS_HOME`):

```
raw_specs: 222        registry_tools: 221      duplicate_names: []  (after fix)
aliases: 8            handler_shared: []       placeholder_candidates: 5 (4 false
                                               positives reviewed; 1 honest stub)
by_risk: READ 105, LOW 59, EXTERNAL 25, DESTRUCTIVE 29, PHYSICAL 3
by_agent: laptop 82, research 15, calendar 13, coding 13, memory 13, design 12,
          phone 10, planner 10, email 8, scheduler 8, vision 6, laptop_center 6,
          watch 6, home 5, robotics 5, car 5, automation 4
agents: 17 (15 named classes + generic ToolAgent for planner and automation)
handler execution probe: 30 handlers run, 24 ok, 6 honest failures
```

## Core capability groups

| Feature | Implementation | Status | Evidence |
|---|---|---|---|
| Natural-language command pipeline | `jarvis/core/planner.py` (RulePlanner + model planner), `jarvis/core/orchestrator.py` | VERIFIED | 118 planner routing tests; approval-gated execution exercised in `tests/test_execution_authority.py` |
| Permission engine + approvals | `jarvis/security/policy.py`, orchestrator approval path | VERIFIED | Confirmation is re-checked before `agent.execute`; `resolve_confirmation` refuses a record the engine did not grant (`orchestrator.py:2813-2832`) |
| Coding agent (single) | `jarvis/tools/coding*.py`, `jarvis/coding/*` | VERIFIED | Real git worktree, real edits, real test run; `ProposeCodeFix` round-trips through a stub provider in `tests/test_v287_provider_inference.py` |
| Developer Team (multi-agent) | `jarvis/coding/agent_team.py`, `planning.py`, `integration.py` | VERIFIED | Live run produced a 3-task DAG, real worktrees, real merges; 81 orchestration tests; caps `MAX_TEAM_TASKS=6`/`MAX_TEAM_CONCURRENCY=4` matched by the native view |
| Missions | `jarvis/core/mission_runner.py`, `jarvis/api/missions_routes.py` | VERIFIED | Per-step policy re-evaluation; evidence ids per condition; mission tests green |
| Memory | `jarvis/tools/memory*`, `jarvis/memory/` | VERIFIED | 13 tools against a real SQLite store; export withholds sensitive rows by default |
| Calendar / Tasks | `jarvis/tools/calendar.py`, `google_tasks.py` | PARTIAL | Real Google API path; no credentials on this machine, so AUTH_ERROR is surfaced honestly |
| Email | `jarvis/tools/email.py`, `jarvis/integrations/email_provider.py` | VERIFIED | Real IMAP/SMTP & Maildir; reading now uses `BODY.PEEK[]` (does not set `\Seen`) |
| Files | `jarvis/tools/files.py`, `files_ops.py` | VERIFIED | Reversible trash, `_path_guard` + `_home_guard`, diff-apply safety policy (12-vector probe) |
| Browser | `jarvis/tools/browser*.py` | PARTIAL | Playwright controller real; actuations confirmation-gated; layout tests skip without a browser environment |
| Desktop control | `jarvis/tools/desktop_native.py`, `desktop.py` | PARTIAL | Native AX executor real; two legacy osascript actuations deliberately unrouted |
| Local model (LM Studio) | `jarvis/gateway/providers.py`, `router.py` | VERIFIED | Real completion from `127.0.0.1:1234`; live worker fixed a real bug in 9.92 s; keyless loopback fixed 2026-12-04 |
| AI Studio | `jarvis/interop/ai_studio.py` | BLOCKED | Service live, credential absent — see `VANTAGE_INTEGRATION_MATRIX.md` |
| ActionMesh | `jarvis/interop/actionmesh.py` | BLOCKED | No instance reachable — see matrix |
| Voice | `jarvis/voice/` | PARTIAL | Wake-word + session logic tested; microphone permission/hardware not exercised |
| Phone companion | `jarvis/companion/` (gateway, TLS, pairing) | PARTIAL | Pairing redeem + cert pinning tests pass; no Android hardware run on this machine |
| Native macOS app | `macos/Vantage/Sources/` | VERIFIED | `swift build -c release` clean; 59 NavItem cases all reachable; 95 client routes all resolve to real backend routes |
| Dashboard | `dashboard/*.html`, served on `:8765/dashboard` | VERIFIED | Packaged acceptance HTTP 200 from the bundle's own directory |

## Agent census

17 agents dispatch the same way: `Agent.execute(PlannedAction, ToolContext)` →
Control Tower admit → policy `evaluate()` → handler. No agent returns a canned
report. Missions re-evaluate policy per step (`missions_routes.py:1074`).

| Agent | Tools | Agent | Tools | Agent | Tools |
|---|---|---|---|---|---|
| laptop | 82 | coding | 13 | scheduler | 8 |
| research | 15 | memory | 13 | vision | 6 |
| calendar | 13 | design | 12 | laptop_center | 6 |
| | | phone | 10 | watch | 6 |
| | | planner | 10 | home | 5 |
| | | email | 8 | robotics | 5 |
| | | | | car | 5 |
| | | | | automation | 4 |

## Honest stubs and dead surfaces (declared, not hidden)

- `get_location_summary` — no location subsystem exists; returns
  `ok=True` (the handler completed and reported honestly, the project's existing
  convention for an unavailable provider reading) with `verification=FAILED`, so
  no VERIFIED chip renders. Corrected wording 2026-12-04.
- `click_desktop` / `type_desktop_text` — legacy osascript actuations refused by
  macOS assistive-access (`-25211`); deliberately unrouted, reachable only via
  API/confirmation. Ledger: `tests/test_phase28_reading_is_not_writing.py`.
- `dashboard/ai_settings.html` — was never mounted (no route served it, every
  call 404'd); deleted 2026-12-04 (`ad8f359`).
- `ProvidersView.swift` — referenced nowhere in `Sources`; the sidebar's
  `.providers` screen renders `ProviderTabsView()`. See "Open items" below.

## Open items (not yet fixed at time of writing)

- P2 — `verify_packaged_app.sh` is blocked by the instance guard while the
  production app is running.
- P2 — empty declared `writes` disables the team's ownership check.
- P3 — 17 unlabeled `Picker("")` sites and several icon-only controls need
  accessibility labels (native UI audit, 2026-12-04).
- P2 — route health is in-memory; a previously verified provider that now fails
  reads "No route observations yet" after a restart until re-tested.

### Fixed after this registry was first written

- The companion gateway approved a prefix path and forwarded a different one:
  `/missions/../openapi.json` passed the allowlist and arrived as
  `/openapi.json` with the master token (`e4ba733`). Encoded forms too.
- `ProvidersView.swift` was unreferenced dead UI — removed (`9bbfa3a`).
- A cancelled/timed-out Developer Team run leaked its worktree and branch —
  cleanup now runs on that path (`57c65e1`).
- `POST /n8n/workflows/{key}/run` ran a consequential workflow on a body flag
  with no approval record — it now requires one (`5973ea4`).
- `ActivityView` rendered the server's `granted` outcome as a meaningless grey
  circle — it now has an icon and colour (`2a8de33`).
