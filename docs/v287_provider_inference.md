# v2.8.7 — the inference pipeline proven with a local compatible endpoint

Agent B deliverable. Every claim below was produced by a command run on
2026-11-23 in the `v27-product` worktree (`feat/v28`), and every test in
`tests/test_v287_provider_inference.py` drives **real** code against a **local**
OpenAI-compatible stub. Nothing here touches `:8765`, `~/.jarvis-forge`, or the
developer's Keychain. No production file was modified.

Pytest companion: `tests/test_v287_provider_inference.py` (**10 passed**, exit 0).

```bash
.venv/bin/python -m pytest tests/test_v287_provider_inference.py -q -p no:cacheprovider
# 10 passed, 1 warning in ~5.5s   (warning is a Starlette/httpx deprecation, not ours)
```

## What is proven, and what is *not*

| Claim | Status | Why |
|---|---|---|
| The inference **pipeline** works with a local OpenAI-compatible endpoint | **PROVEN** | Real adapter -> real HTTP -> real parse -> real proposal -> real apply -> the repo's own `pytest` goes green. |
| A real model **reasoned** about the fix | **NOT CLAIMED** | The stub computes the answer deterministically from the bytes it received. Real inference still needs the user's key (see "Remaining blocker"). |
| The v28 adapters accept the documented OpenAI shape **unmodified** | **PROVEN** | No field had to be invented on either side; see the wire contract table. |
| A client-computed digest is authorisation | **REFUTED / regression-guarded** | `test_routes_refuse_apply_without_a_review` shows an unapproved proposal is refused (409). |

## The stub — `scripts/v287_stub_provider.py`

A **stdlib-only** (`http.server`) server on `127.0.0.1:<ephemeral port>`. It is
*not* a model. It speaks exactly the subset the adapters use, read from source
before it was written (not guessed):

### `POST /v1/chat/completions`

Request the adapter sends (`OpenAIProvider._chat_request`, verified in-test):

```json
{
  "model": "vantage-stub-coder",
  "messages": [
    {"role": "system", "content": "You are a precise code-fixing assistant. ..."},
    {"role": "user", "content": "Repository: ...\n\nGoal: ...\n\nFiles:\n### calc.py\n..."}
  ],
  "temperature": 0.1,
  "stream": false,
  "response_format": {"type": "json_object"}
}
```

Response it returns (the only fields `OpenAIProvider.parse` reads are
`choices[0].message.content`, plus optional `model`/`usage`):

```json
{
  "id": "chatcmpl-v287-stub",
  "object": "chat.completion",
  "model": "vantage-stub-coder",
  "choices": [{"index": 0,
               "message": {"role": "assistant",
                           "content": "{\"path\":\"calc.py\",\"old\":\"return a - b\",\"new\":\"return a + b\",\"rationale\":\"...\"}"},
               "finish_reason": "stop"}],
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
}
```

The `content` string is the `{"path","old","new","rationale"}` object
`provider_agent._SYSTEM_PROMPT` asks for. The stub only produces the *right*
`path`/`old` when the file text actually arrived in the request — it parses the
`### <path>` sections from the user message — so a passing test proves the
adapter transmitted the file, not that a mock agreed.

### `GET /v1/models`

```json
{"object": "list", "data": [{"id": "vantage-stub-coder", ...}, {"id": "vantage-stub-chat", ...}]}
```

Parsed by `jarvis.gateway.providers.discover_models`.

### `GET /health`

`{"ok": true}` — a manual liveness check; not used by the app.

Run it by hand: `python scripts/v287_stub_provider.py --port 0` prints
`serving on http://127.0.0.1:<port>/v1`.

## Did the real code accept the documented shapes unmodified?

**Yes.** Every assertion the tests make is about bytes that actually crossed the
socket (the stub records each request), and no field had to be invented:

- Model, `stream:false`, `response_format:{"type":"json_object"}`, and the
  `system`/`user` message split are exactly what `OpenAIProvider._chat_request`
  builds; the stub accepts them as-is.
- The reply's assistant text is read from `choices[0].message.content` exactly as
  `OpenAIProvider.parse` expects; no extra field was needed.
- The `Authorization: Bearer <key>` header is what `AIProvider.headers()` sends;
  `Chat2APIProvider` (`REQUIRES_KEY = False`) sends **no** header, as designed.

## Authentication, the way a user configures it

Two provider shapes are exercised, covering both key and keyless:

- `openai_compatible` — a hosted-vendor shape; `REQUIRES_KEY is True`, so a keyless
  instance reports `configured() == False` (tested). The pipeline tests supply a
  **dummy** key (`"dummy-key-not-a-secret"`) held only in the throwaway `Settings`
  object; it never touches disk or the Keychain.
- `chat2api` — a loopback connector; `REQUIRES_KEY is False`, so the pipeline and
  the **HTTP-route** tests run with **no secret anywhere**.

The selection path is also driven for real: `save_selection(home, provider=...,
model=..., base_url="http://127.0.0.1:<port>/v1")` then `_overlay_ai_selection`
(what `get_settings()` runs at startup) points `select_provider()` at the stub.
The test asserts the adapter's `base_url` resolves to the stub and that
`configured()` correctly reports `False` when the selection has no key.

## The full secure lifecycle (both flavours)

### Direct store path (`test_full_lifecycle_store_review_apply_...`)

1. `propose_code_fix(ctx, workspace_id, goal="fix the failing test", paths="calc.py")`
   → `ok`, a unified diff, and `change == {path:"calc.py", old:"return a - b",
   new:"return a + b"}`.
2. `proposals.create(...)` with the **real** `source_hash` of the whole file.
3. `proposals.decide(approve=True)` → status `approved`, `approved_digest ==
   proposal_digest`.
4. `changes.propose` + `changes.apply` (the route's own mechanics) → file written,
   backup created.
5. `proposals.mark_applied(...)` → status `applied`.
6. The disposable repo's **own** `pytest` now exits 0 (it exited non-zero before).

### HTTP routes (`test_routes_propose_decide_apply_end_to_end`)

`POST /workspaces/{ws}/propose-fix` → `POST .../proposals/{id}/decision
{"decision":"approve"}` → `POST .../apply-fix {"proposal_id": id}` — all `200`;
the repo's `pytest` then exits 0. The apply route refuses (`409`) a proposal with
no recorded review (`test_routes_refuse_apply_without_a_review`), so the
V28.5 "client supplies its own patch" hole stays closed.

## Pipeline findings

No pipeline **defect** was found — the adapters, the JSON parser, the proposal
store and the apply route all behaved as their source says. Three
**observations** worth recording for the lead:

1. **`openai_compatible` genuinely requires a key** (`REQUIRES_KEY = True`). A
   user pointing it at a keyless local server must either put a dummy value in
   `llm.env` or use a `REQUIRES_KEY = False` connector (`chat2api`, `9router`).
   This is by design, not a bug, but it is the exact prerequisite a keyless local
   setup runs into.
2. **The fix's correctness depends on the model copying `old` verbatim.** The
   stub echoes the buggy line it was sent; a real model that paraphrases `old`
   makes `changes.propose` return `applies=False` ("could not find that text"),
   which the tool reports honestly rather than guessing. That is the intended
   safety behaviour, but it means real-model reliability is bounded by prompt
   adherence, not by the pipeline.
3. **`propose_code_fix` requires a configured model id** (`settings.llm_model`).
   A selection that names a provider and base URL but leaves the model empty
   fails before the HTTP call — correct, and worth telling a user who configured
   only half the screen.

## Live-vendor measurement — MEASURED

`PROVIDER_LIVE_VENDOR_CALL: MEASURED` (2026-11-23). The stub run above proves the
wire deterministically; this run proves a **real model** reasoned about the fix.
`scripts/v287_live_inference.py run` drove the same secure lifecycle against the
user's configured provider — a local OpenAI-compatible router at
`http://127.0.0.1:20128/v1`, model `groq/openai/gpt-oss-120b` — with **no stub in
the path**:

```
${REPO} start: RED (the disposable repo's own pytest, exit 1)
>> asking the real model for a fix ...
  path = calc.py
  old  = '    return a - b'
  new  = '    return a + b'
>> applied; backup at .../.jarvis_backups/calc.py.<ts>.bak
PASS: the real model produced a fix that turned the disposable repo's own test green.
PROVIDER_LIVE_VENDOR_CALL: MEASURED
```

The model returned a clean relative path and a verbatim `old` (so
`changes.propose` matched and applied without guessing), and the repo's **own**
test — not one we wrote to agree — exited 0 afterward. Configuration came only
from `~/.jarvis-forge/llm.env` (written at mode 0600 by `set-key`); nothing was
exported in the shell.

### Notes for reproducing

- **Address the router on `127.0.0.1`, not `localhost`.** `localhost` resolves
  to IPv6 `::1` first on this machine, and that listener refuses; the router
  binds IPv4. A base URL of `http://localhost:20128/v1` fails with HTTP 000.
- The adapter appends `/chat/completions`, so the base URL **must** include
  `/v1` (`http://127.0.0.1:20128/v1`).
- The router exposes hundreds of models with per-key entitlements; not every id
  is callable (`zen/openai/...` returned 403 `access_denied`). `groq/openai/gpt-oss-120b`
  and `gemini/gemini-3-flash-preview` both answered 200 and honoured
  `response_format: json_object`.
- A provider key is a credentialed secret. `set-key` reads it from stdin so it
  never lands in shell history, a process argument list, or tool output; `run`
  never prints it. If a key is ever pasted into an interactive session, rotate
  it afterward.