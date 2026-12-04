# Vantage integration matrix — 2026-12-04

Evidence for what each advertised integration actually does. Status is strict:
COMPLETE = a real request/response is proven; PARTIAL = works with a stated
limit; BLOCKED = an external credential/endpoint is absent; PLACEHOLDER = UI or
config exists without a real request path; DEPRECATED = not the current product.

| Integration | Advertised where | Implemented where | Status | Evidence |
|---|---|---|---|---|
| **Local OpenAI-compatible model (LM Studio)** | AI Settings / Connections screens; `jarvis/gateway/providers.py` `OpenAICompatibleProvider` | `jarvis/gateway/router.py` `ModelRouter.complete`/`complete_json` | **COMPLETE** | `complete()` returned real text `'ok'` from `127.0.0.1:1234`; `plan_from_goal` produced a valid 3-task DAG under the production profile (`plan ok: True`); live worker path `test_the_default_worker_finds_and_fixes_a_real_bug` **passed in 9.92 s** (model `mist-8b` edited a real worktree and the test went green). |
| **Ollama** | provider registry | same adapter family | PARTIAL | Probe code present; no Ollama server ran during this audit. Same OpenAI-compatible client, so the request path is shared with the proven LM Studio path. |
| **AI Studio** | AI Settings screen; live tests | `jarvis/gateway/` + live test `tests/test_live_ai_studio_p9.py` | **BLOCKED (owner credential)** | Test skips with "no real API key configured". Requires an owner API key. See owner-action block. |
| **ActionMesh (AMP/1.0)** | mission/orchestration UI | `tests/test_live_actionmesh_p9.py` probes `57121`/`49429` | **BLOCKED (owner endpoint)** | "no ActionMesh (AMP/1.0) instance reachable". Requires a running ActionMesh endpoint. |
| **9router / other OpenAI-compatible** | provider registry | `jarvis/gateway/providers.py` | PARTIAL | Shared client; no live endpoint configured here. |
| **Filesystem tools** | tool palette | `jarvis/tools/files.py`, `files_ops.py` | COMPLETE | Bounded by `_safe_target` (traversal/.git/test refusals); covered by `tests/test_local_coder.py` and file-tool tests. |
| **Browser tools** | tool palette / Browser view | `jarvis/tools/browser.py`, `browser_controller.py` | PARTIAL | Require a browser automation environment; layout tests skip without it. |
| **Terminal tools** | tool palette | `jarvis/tools/base.py` `run_command` (argv, no shell, scrubbed env) | COMPLETE | Explicit argv, no `sh -c`, scrubbed child env; covered by tool tests. |
| **Agent orchestration** | Developer Team / Mission Control | `jarvis/coding/agent_team.py`, `mission_runner.py` | **COMPLETE** | Real worktrees, real edits, real test evidence, real `git merge`; live run today; c7 artifact records 3/3 COMPLETED integrated with spec unchanged. 81 orchestration/approval tests pass. |
| **Dashboard** | web UI on `:8765/dashboard` | `dashboard/*.html`, served by backend | COMPLETE | Packaged acceptance: HTTP 200 from the bundle's own directory; identity `0.2.0@c3bdedf`. |

## Live connectivity evidence

```
# LM Studio, real inference through Vantage's own ModelRouter (production profile)
$ VANTAGE_RUNTIME_MODE=production .venv/bin/python - <<'PY'
... ModelRouter().complete(...) ... plan_from_goal(...)
PY
complete: 'ok'
plan ok: True err: None
```

## Owner actions (exact)

1. **AI Studio** — provide an API key, then in AI Settings select it as the provider.
   Verify: `curl -s -X POST http://127.0.0.1:8765/ai/test -H 'X-Jarvis-Token: <token>' -d '{"provider":"ai_studio"}'`
   returns a 200 with a model reply; `pytest tests/test_live_ai_studio_p9.py -q` no longer skips.
2. **ActionMesh** — start an AMP/1.0 instance reachable on the probe ports (or configure its host).
   Verify: `pytest tests/test_live_actionmesh_p9.py -q` runs instead of skipping.

Do not paste credentials in chat. Store the AI Studio key through the app's own AI Settings screen (it writes to the secure store), not by editing source.
