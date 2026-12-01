# Test tiers

Every test in `tests/` declares, by *what it needs*, which tier it is in. The
tier decides whether it runs on a plain `pytest tests/`, or skips until you
satisfy a prerequisite. Read this before adding a test that talks to the
network, a model, a device, or the packaged app.

The rule the tiers enforce is the repo's own (`CLAUDE.md`, "Evidence"): a
**skip with a genuine missing prerequisite is honest**; a failure the
environment cannot avoid is noise that hides real breakage. So a test that
needs something absent should `pytest.skip("...")` with a reason, never
`ConnectionRefusedError` out of the run. None of these tiers weakens an
assertion — when the prerequisite *is* present the test runs exactly as
written.

| Tier | Needs | Runs on a bare `pytest tests/`? | How to run |
|---|---|---|---|
| **unit** | Nothing but the interpreter + installed deps. No sockets, no subprocess beyond an installed tool, no model. | Yes. | `pytest tests/` |
| **isolated integration** | A real FastAPI `TestClient` (`app` imported in-process), or a real uvicorn on a scratch home via the `isolated_server` fixture. No external process, no real profile. | Yes. | `pytest tests/` |
| **cross-process** | Spawns a child (`run.py`, the gateway, a sibling interpreter) and asserts on its real behaviour, on a temp `JARVIS_HOME`. Slow but self-contained. | Yes (slow). | `pytest tests/ -k <name>` |
| **live-backend** | A backend *already running* on `127.0.0.1:8765`. Compares a shipped client model / wire contract against the bytes the real server sends. | **Skips** unless a backend answers `/health/identity`. | start one (below), then `pytest tests/test_r85_*.py tests/test_macos_health_decode.py` |
| **real-model** | A configured AI provider and network to it. | Skips without a provider key. | configure a provider, then run the `*provider*` / `*chat*` files |
| **packaged** | A built macOS bundle (`build_app.py && install_app.sh`) or a built APK. | Skips when the artifact is absent. | build, then run `tests/test_packaged_*.py` (see `benchmarks/`) |
| **native-GUI** | A logged-in GUI session driving the Swift app / Playwright browser. | Skips headless. | run on the desktop; see `tests/test_phase92_browser_automation.py` |
| **physical-device** | An attached phone / watch / emulator. | Skips when `adb devices` is empty. | attach a device; see `tests/test_r87_android_companion_state.py` |
| **owner-dependent** | The developer's **real** profile at `~/.jarvis-forge` (the real token, real stored rows). | **Skips** unless a live backend *and* the real token are present. | start the backend as your normal user (below) |

## The live-backend prerequisite

The live-backend and owner-dependent tiers share one prerequisite: a real
backend on `:8765`.

```bash
.venv/bin/python run.py            # backend + dashboard on 127.0.0.1:8765
```

The gate lives in `tests/conftest_live.py` and is exposed through the
`live_backend` fixture (declared in `tests/conftest.py`, since a plain module's
fixtures are not auto-discovered). A test that requests `live_backend`:

1. probes `GET /health/identity` once (1 s timeout; the endpoint is open by
   design — `test_backend_lifecycle.py` pins that);
2. `pytest.skip(...)` with the command above if nothing answers;
3. otherwise runs unchanged against `BACKEND_BASE`.

### Why these are *not* pointed at a temp profile

A temp profile (a fresh `JARVIS_HOME`) is the right fix for a test that reads
*the contract* — and the project already uses it: `tests/isolated_server.py`
starts a real uvicorn on a scratch home so the browser tests stop writing into
the owner's calendar. That pattern is the **isolated integration** tier.

The live-backend tier is different on purpose: it compares the shipped
iOS/Android/macOS models against the payloads from a **running** server whose
payloads carry live state (mixed-type `security`/`privacy` maps, the actual
device rows, the audit vocabulary that has occurred). A blank test home does not
reproduce that state, so pinning these to a temp profile would make the check
compare against a degenerate payload and pass for the wrong reason. They are
therefore **owner-dependent**: they need the real profile, and they skip — with
a reason — when the real `~/.jarvis-forge/api_token` is absent or is the
hermetic suite's own token.

## Cross-test isolation that already exists

`tests/conftest.py` sets a per-session `JARVIS_HOME` before any `jarvis` import
and resets, per test, the singletons that leak:

- the rate limiter and the in-memory keyring (`_reset_rate_limiter`,
  `_fresh_keyring`);
- the AI-provider selection, the embedding cache, route health, and the
  memory/message/consolidation rows (`_fresh_ai_selection`);
- **the environment** (`_pin_private_home`): two tests assign
  `os.environ["JARVIS_HOME"]` to a fresh temp dir and never restore it
  (`test_r82_offline_fallback_honesty.py`, `test_file_operations_acceptance.py`).
  Because `_fresh_ai_selection` resets `settings.home` from
  `os.environ["JARVIS_HOME"]` before *every* test, a leaked env var would
  re-point the process-wide settings — and so every singleton a later test
  builds — at the wrong home. `_pin_private_home` pins the env back so per-test
  isolation stays deterministic.

If a new test mutates a process-wide singleton or an environment variable,
restore it (or use `monkeypatch`, which restores automatically). Prefer
`monkeypatch.setenv` over `os.environ[...] =` for exactly this reason.