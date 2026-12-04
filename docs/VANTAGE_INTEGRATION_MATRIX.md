# Vantage integration matrix — 2026-12-04

Evidence for what each advertised integration actually does. Status is strict:
COMPLETE = a real request/response is proven; PARTIAL = works with a stated
limit; BLOCKED = an external credential/endpoint is absent; PLACEHOLDER = UI or
config exists without a real request path; DEPRECATED = not the current product.

| Integration | Advertised where | Implemented where | Status | Evidence |
|---|---|---|---|---|
| **Local OpenAI-compatible model (LM Studio)** | AI Settings / Connections screens; `jarvis/gateway/providers.py` `OpenAICompatibleProvider` | `jarvis/gateway/router.py` `ModelRouter.complete`/`complete_json` | **COMPLETE** | `complete()` returned real text `'ok'` from `127.0.0.1:1234`; `plan_from_goal` produced a valid 3-task DAG under the production profile (`plan ok: True`); live worker path `test_the_default_worker_finds_and_fixes_a_real_bug` **passed in 9.92 s** (model `mist-8b` edited a real worktree and the test went green). |
| **Ollama** | `jarvis/gateway/local_runtimes.py:36-43` (detection only; not in any add-provider picker) | same adapter family | PARTIAL | Detection code present, nothing on `:11434` during this audit; inference would ride the proven `openai_compatible` path. |
| **AI Studio** | `InteropConnectionsView.swift:37`; `jarvis/api/interop_routes.py:83-84` | `jarvis/interop/ai_studio.py` (`/vantage/v1/discover,models,inference`) | **BLOCKED (owner credential)** | The service **is running** (`Server: StudioAPI/2` on `127.0.0.1:17801`; `/vantage/v1/discover` → `401 {"ok":false,"error":"unauthorized"}`). No scoped credential is stored, and Vantage deliberately never sends the master token. Every `/vantage/v1/*` route therefore stays unverified. See owner action 1. |
| **ActionMesh (AMP/1.0)** | `InteropConnectionsView.swift:37`; `jarvis/api/interop_routes.py:88-89` | `jarvis/interop/actionmesh.py`; execute route `interop_routes.py:439` | **BLOCKED (owner endpoint)** | Nothing answers on `:57121`/`:49429` (`GET /interop/status` → `state: UNREACHABLE`). Requires a running ActionMesh. See owner action 2. |
| **9Router** | `ProvidersView.swift:396`; `provider_categories.py:79` | `jarvis/gateway/providers.py:760`, health probe `:820` | **PARTIAL** | `/api/health` = `{"ok":true}` and a real completion through it succeeded (`ModelRouter.complete -> 'ok'`, base `127.0.0.1:20128/v1`); `/v1/models` hangs (curl `HTTP 000`) and its card reported `configured:false` -- fixed 2026-12-04 (§P0-2 below). |
| **Chat2API** | `ProvidersView.swift:397` | `providers.py:1049` (`REQUIRES_KEY=False`) | **BLOCKED (nothing listening)** | Nothing on `:8099`; the card still shows `configured:true`, which is the route-health ledger reporting the last saved config, not a live claim. |
| **Filesystem tools** | tool palette | `jarvis/tools/files.py`, `files_ops.py` | COMPLETE | Bounded by `_safe_target` (traversal/.git/test refusals); covered by `tests/test_local_coder.py` and file-tool tests. |
| **Browser tools** | tool palette / Browser view | `jarvis/tools/browser.py`, `browser_controller.py` | PARTIAL | Require a browser automation environment; layout tests skip without it. |
| **Terminal tools** | tool palette | `jarvis/tools/base.py` `run_command` (argv, no shell, scrubbed env) | COMPLETE | Explicit argv, no `sh -c`, scrubbed child env; covered by tool tests. |
| **Agent orchestration** | Developer Team / Mission Control | `jarvis/coding/agent_team.py`, `mission_runner.py` | **COMPLETE** | Real worktrees, real edits, real test evidence, real `git merge`; live run today; c7 artifact records 3/3 COMPLETED integrated with spec unchanged. 81 orchestration/approval tests pass. |
| **Dashboard** | web UI on `:8765/dashboard` | `dashboard/*.html`, served by backend | COMPLETE | Packaged acceptance: HTTP 200 from the bundle's own directory; identity `0.2.0@c3bdedf`. The Add-key dropdown now lists the server's real providers (2026-12-04) instead of five ids with no adapter. |

## Live connectivity evidence

```
# LM Studio, real inference through Vantage's own ModelRouter (production profile)
$ VANTAGE_RUNTIME_MODE=production .venv/bin/python - <<'PY'
... ModelRouter().complete(...) ... plan_from_goal(...)
PY
complete: 'ok'
plan ok: True err: None
```

## Defects found and fixed during this audit (2026-12-04)

- **P0-1 — first-run LM Studio needed a fake key.** A loopback endpoint now
  authenticates nobody by design: `OpenAICompatibleProvider.KEYLESS_IF_LOOPBACK`
  makes a configured local server callable with no key, and the router no longer
  falls silently to the offline planner on a fresh install. 9Router keeps
  requiring its key (its default is loopback too, but it does want auth).
  Commit `d65c632`.
- **P0-2 — a working provider was shown as "Not configured".** The card and Test
  button read the effective key (env/`llm.env` as well as Keychain) instead of
  the Keychain alone. Commit `d65c632`.
- **P1-1 — the dashboard offered five providers with no adapter.** The Add
  dropdown is built from `GET /ai/providers` now. Commit `d65c632`.
- **P2 — testing an ActionMesh connection probed AI Studio.** The test route
  branches on the stored service. Commit `d65c632`.
- **P3 — 9Router model discovery hangs** (`/v1/models` → HTTP 000 while
  `/api/health` is OK and completions succeed). Owner action, not a Vantage bug.
- **Honest areas (no defect):** interop status never over-claims
  (`authenticated:false` always); service discovery fingerprints LM Studio
  instead of trusting port 1234; route-health labels are evidence-built.

## Owner actions (exact)

1. **AI Studio** — a scoped token issued by AI Studio (the service is live at
   `http://127.0.0.1:17801`; non-default address goes in `JARVIS_AI_STUDIO_URL`).
   Why: every `/vantage/v1/*` route demands auth and Vantage never sends the
   master token. It blocks the model listing, loaded-model query and inference.
   Verify completion:
   `curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:17801/vantage/v1/discover`
   → HTTP 200; then `POST /interop/connections/<uuid>/test` → `{"ok":true,...}`.
2. **ActionMesh** — a scoped token from the ActionMesh app plus its listen
   address (default `:57121`, override `JARVIS_ACTIONMESH_URL`). Start it first;
   `GET /interop/status` must flip to `REACHABLE` (or `REACHABLE_AUTH_REQUIRED`,
   then store the credential and test it).

Do not paste credentials in chat. Store them through the app's own Interop
screen (it writes to the secure store), not by editing source.
