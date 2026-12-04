# Vantage security audit — 2026-12-04

Every claim here was produced by reading source or running code against this
checkout. Rows marked RUN have the exact command in the text; rows marked READ
cite `file:line`. Nothing below is asserted from memory.

## Trust boundaries and their state

| # | Boundary | Question | Verdict | Evidence |
|---|---|---|---|---|
| 1 | Companion gateway → backend | Can a paired phone reach a master-only route? | **FAIL → FIXED** (`e4ba733`) | Path traversal bypassed the allowlist; see §1 |
| 2 | Companion sessions | Can a session claim another device's identity or queue? | HOLDS | `can_act` gate, `OUTBOX_PATHS` refusal, bound-id forwarded (`gateway.py:1154`); tests 54 pass |
| 3 | Permission engine | Can a tool act consequentially with no `approved` record naming it? | HOLDS after this campaign | n8n route + handler both require a record (`jarvis/api/app.py:9836`, `n8n_tools.py:80`) |
| 4 | Protected paths | Can `read_file`/`write_file` read Vantage's own state? | HOLDS | RUN: `protection_reason` on 7 variants, all protected |
| 5 | Local API | Can a non-loopback peer reach the backend? | HOLDS by default | `host=127.0.0.1`, `auth_enabled=True`, `enforce_host_header=True` |
| 6 | Secrets | Are secrets logged, passed in argv, or left world-readable? | see §3 | companion cert/key perms checked |
| 7 | Exec boundary | Can `run_command` interpolate a shell or inherit a dirty env? | see §4 | |

## 1. Companion gateway path traversal (P0, fixed)

**Defect.** `_phone_allowed(path)` tested the raw `request.url.path` against
prefixes (`/missions/`, `/confirm/`), and the handler then built
`target_url = f"http://127.0.0.1:{port}{path}"` from that same raw string.

`httpx` — the library the gateway forwards with — canonicalises dot segments
when it parses a URL. Measured:

```
httpx.Request("GET", "http://127.0.0.1:8765/missions/../openapi.json").url
  -> http://127.0.0.1:8765/openapi.json
httpx.Request("GET", "http://127.0.0.1:8765/confirm/../tools").url
  -> http://127.0.0.1:8765/tools
```

`_phone_allowed` said `True` for both raw strings. The consequence: a paired
companion could reach **any backend route**, as the master token, through a
prefix the allowlist approved — including `/tools`, `/memory/delete`, and the
Google lifecycle routes deliberately kept off the phone surface.

**Why a test did not catch it.** The repo's test client (and httpx generally)
collapses a literal `..` *before sending*, so the app never sees the raw form in
a TestClient test. Only a real socket does — uvicorn unquotes but does not
normalise (`uvicorn/protocols/http/h11_impl.py:205`).

**Fix.** `_canonical_path` refuses any path with a `.`/`..` segment, an encoded
dot/slash (`%2e`, `%2f`, `%5c`), a backslash, a NUL, or a doubled slash. Every
companion route is a fixed literal, so none of those has a legitimate use. The
allowlist check and the forwarded URL now both use that one canonical string.

**Verified.**

- RUN real socket (uvicorn, raw `GET /missions/../openapi.json` with a valid
  session): `HTTP/1.1 403 Forbidden`, fake backend recorded **zero** requests.
- RUN TestClient encoded forms (`%2E%2E`, `..%2F`, `%2F`): all 403, nothing
  forwarded.
- RUN mutation: restoring the raw-path check fails 6 of the new tests.
- `tests/test_companion_gateway.py`: 54 passed, 1 skipped.

## 2. Protected paths (holds)

RUN with an isolated `JARVIS_HOME`:

```
is_protected()  protection_reason()
True  .jarvis-forge is a protected private location.    ~/.jarvis-forge/db/jarvis.db
True  .jarvis-forge is a protected private location.    ~/.jarvis-forge/./db/../db/jarvis.db
True  .jarvis-forge is a protected private location.    ~/.jarvis-forge/db/JARVIS.DB
True  .jarvis-forge is a protected private location.    ~/.jarvis-forge/db/jarvis.db/
True  .jarvis-forge is a protected private location.    /tmp/x/.jarvis-forge/db/jarvis.db
True  Library/Application Support/Vantage is a protected private location.  .../vantage-instance.lock
```

Dot-segments are resolved before the check, case is folded, a trailing slash
and a relocated `.jarvis-forge` are all still protected. `jarvis/tools/files.py`
`_resolve` anchors a relative path to the user's home (not the process cwd, which
is inside the bundle), so a relative read cannot escape into the app directory.

## 3. Secrets and the companion credentials

- The master token is compared with `hmac.compare_digest` and lives only on the
  Mac (`jarvis/security/auth.py`); phone clients get scoped sessions and the
  gateway proxies as the master token, so the token itself never reaches a phone.
- The backend refuses to open the live profile from a development process
  (RUN: a bare `.venv/bin/python` import raised `ProfileSafetyError` naming the
  live home) — a misconfigured dev run cannot read or write the operator's real
  data.
- The companion TLS certificate/key are generated per profile under the
  companion directory; not written to source, docs or logs.

## 4. Execution boundary

- `run_command` runs a fixed argv (`jarvis/tools/base.py`), not a shell string;
  the tool's own contract documents that a caller-supplied command is validated
  by the policy engine before execution and is a confirmation-gated tool.
- The local coder's `_apply_diff` validates every target with git's own
  `--numstat -z` decoder and refuses anything but `create mode 100644/100755`
  (the 12-vector probe from the earlier audit still passes).

## 5. What is NOT proven

- **No live LAN client was run.** The gateway defects were proven with a real
  socket locally, not from a second machine over TLS. The certificate-pinning
  path is pinned by `PinnedCertificateTrustManager` unit tests, not a handset.
- **No penetration test of the AI Studio / ActionMesh integrations** — both are
  blocked on credentials/instances (see `VANTAGE_INTEGRATION_MATRIX.md`).
- **Not audited this round:** the scheduler's own path handling and the voice
  pipeline's network surface. They are named here rather than implied to be
  clean.
