# Execution Authority Map

Every front door that can cause work to happen, where its authorization gate
lives, where it executes, and how its result is verified. Line numbers are
against commit `3e38aff` (feat/v28). The companion file
`tests/test_execution_authority.py` pins the invariants this map rests on, so a
change that breaks one of them fails a test rather than silently widening a path.

The single authority the whole product is meant to share is **the permission
engine** (`jarvis/security/policy.py`, `PermissionEngine.evaluate` ->
`classifier.decide`): it returns `EXECUTE`, `CONFIRM` (minting a confirmation
record) or `BLOCK`, and it is re-run at execution time via `pre_execute_check`.
Where a path does not call it, that is called out below.

## Entry points

| Entry point | Gate (authorization) | Execution | Verification | file:line |
|---|---|---|---|---|
| `POST /command` (chat/text) | `classifier.classify_command` (hard guard) -> planner -> `policy.evaluate` | `agent.execute` in `_execute_plan` | tool's own `Verification` on the result; action audited | route `jarvis/api/app.py:1533`; guard `jarvis/core/orchestrator.py:1700`; plan `orchestrator.py:2157`; execute `orchestrator.py:2256` |
| Voice (`POST /voice/command`) | identical: voice session calls `core.handle` -> same pipeline | same `agent.execute` | identical to `/command` | `jarvis/voice/session.py:203`; `api/app.py:3759` |
| `POST /confirm/{id}` (generic hub) | `policy.resolve` (expiry, mission-owned refusal, self-approval) + `policy.pre_execute_check` re-run | `agent.execute` after revalidation | tool result + audit | route `api/app.py:1711`; resolve `orchestrator.py:2432`; revalidate `orchestrator.py:2667`; execute `orchestrator.py:2712` |
| `POST /missions/{id}/run` | `_gate_factory` -> `policy.evaluate`; a `CONFIRM` is **refused**, never auto-approved | `_executor_factory` -> `agent.execute` | `MissionRunner._verify_all` independent observers (`outcome_assurance`) | run `api/missions_routes.py:612`; gate `missions_routes.py:1056`; executor `missions_routes.py:1184`; verify `core/mission_runner.py:1357` |
| Coding tool `run_coding_agent` via `/command` | `policy.evaluate` (tool is `EXTERNAL`, `requires_confirmation=True`) | `run_coding_agent` in a git worktree | the agent's own answer; audit | spec `tools/coding_agent.py:503`; run `tools/coding_agent.py:347` |
| `POST /coding/tasks` (dedicated route) | **no `policy.evaluate`; only `Protected` (master token)** | calls `run_coding_agent` directly | snapshot diff + agent answer | route `api/app.py:3143`; direct call `api/app.py:3171` |
| Companion `/companion/*` (phone) | gateway `validated_binding` (session + device still trusted) then `_validated_device_id` on the backend | proxied as master token to the ordinary `/command`/mission path | same as the proxied path | gateway `companion/gateway.py:607` & `:1085`; device `api/app.py:769` |
| Generative (`/generative/document`, `/generative/presentation`, `/canvas/run`) | **no `policy.evaluate`; only `Protected`** | writes docs/slides to the asset store; AST-allowlist arithmetic | none beyond the model returning text | `api/generative_routes.py:255`, `:311`, `:184`; write `:296` |
| Device revoke (`POST /devices/{id}/revoke`) | registry `auth_state=revoked`; `validate_session` reads it fresh | n/a (state change) | session ends on next request | `companion/gateway.py:571`, `:623` |
| Mission verifier (`_verifier_from_spec`) | n/a; data, not code | n/a | resolves kind against `outcome_assurance.KINDS`; unknown -> `None` -> `UNKNOWN` | `core/mission_runner.py:408`; `core/outcome_assurance.py:48` |

## Where they diverge

1. **`/coding/tasks` runs an `EXTERNAL`, confirm-gated tool with no confirmation.**
   `run_coding_agent` declares `requires_confirmation=True`
   (`tools/coding_agent.py:511`), so the `/command` path asks the user first. The
   dedicated route (`api/app.py:3143`) calls the same function at `api/app.py:3171`
   with no `policy.evaluate` and no confirmation minted. Its only check is the
   master-token `Protected` dependency. The tool's confirmation is enforced *by
   the caller*, not by the tool, so the two callers disagree. This is the single
   most important divergence: the same capability is gated on one front door and
   ungated on another. (Mitigation: the phone cannot reach it — `PHONE_ALLOWED_PREFIXES`
   at `api/app.py:342` excludes `/coding/`. So an operator with the master token
   gets it; a paired device does not.)

2. **The generative write path bypasses the engine entirely.**
   `generative_routes.py` contains no reference to `policy`/`evaluate` (verified:
   the only match is the word "policy" in a docstring at line 11). `write_file`
   via `/command` is `EXTERNAL` + confirm-gated; `write_document` via
   `/generative/document` writes into the asset store (`generative_routes.py:296`)
   behind `Protected` alone. A model is asked to author the content, but the
   decision to write is never evaluated against the same risk policy.

3. **A `CONFIRM` means two different things.**
   In the chat path a `CONFIRM` mints a confirmation the user answers, then the
   action runs (`orchestrator.py:2195`). In a mission, the gate treats `CONFIRM`
   as a *refusal* — "a mission does not supply that approval"
   (`missions_routes.py:1097-1101`). A mission therefore never auto-approves a
   consequential step; it either runs under `EXECUTE` or parks. This is
   deliberate, but it means the same tool+params yields "ask" on one path and
   "refused" on another.

4. **A mission-owned confirmation cannot be spent through `/confirm`.**
   `policy.resolve` refuses a record whose `requested_surface == "mission"` and
   returns it still pending (`security/policy.py:588`); the orchestrator turns
   that into `BLOCK` ("a step of a mission is answered on the mission itself",
   `orchestrator.py:2598`). Only the mission runner, which also checks the parked
   id, the plan revision and the step lease, may settle it. So the generic hub is
   *not* a universal confirmation sink — the mission path has its own resolver.

5. **Device revocation is checked in `validated_binding`, not in `session_may_collect`.**
   `session_may_collect` (`gateway.py:664`) inspects only the session entry's
   `can_act`/expiry, not the registry's `auth_state`; device trust is re-read in
   `validated_binding` (`gateway.py:623`), which then deletes the dead session.
   The proxy always calls `validated_binding` first (`gateway.py:1085`) before the
   `OUTBOX_PATHS` check, so the production path is safe — but `session_may_collect`
   called in isolation returns a stale `True` for a revoked device until something
   runs `validated_binding`. The invariant test asserts the production ordering.

## The shared core

Paths 1, 2, 3 (mission executor after the gate), and 7 (companion, after proxy)
all funnel into `agent.execute` through the same `_execute_plan`/executor and
record to the same audit ledger. The permission engine is the common gate for
chat, voice, and the `run_coding_agent`-via-command path; missions add
`MissionRunner`'s independent verification on top. The routes that diverge are
the dedicated operator routes (`/coding/tasks`, generative) and the mission
confirmation sink, each for a stated reason — and each is the place to look if a
"how did that run without asking?" question is ever raised.