# Vantage security audit — 2026-12-04

Findings from reading the code and running it this date, plus the fixes made.
Each item states where it lives, why it matters, what was done, and how it was
verified. "Verified" means a run or a source-level property that a future
session can reproduce, never a claim.

## Security invariants (re-confirmed in source)

| Invariant | Where enforced | Check |
|---|---|---|
| Master backend token stays on the Mac; companions get scoped, revocable sessions | `jarvis/companion/gateway.py` proxies as the master token | Gateway never returns the master token; interop records store only scoped secrets |
| A device may not approve its own risky request | `jarvis/core/orchestrator.py` self-approval guard, `NARROW_SURFACES`, verified gateway proof | `tests/test_execution_authority.py`, `tests/test_confirmation_ownership.py` |
| An approval is claimed once | `_CONFIRM_EXECUTION_LOCK` + `resolve()['claimed']` | `tests/test_phase26_recovery_trust.py` |
| An expired approval does nothing | `resolve()` state check before execution | refusal reply "That approval expired … I did nothing" |
| TLS verification is never disabled | `jarvis/companion/server.py` uses `verify=<cert>`; the client pins the leaf fingerprint | `tests/test_native_launch_isolation_p9.py`, companion tests |
| Parameterized SQL only | `jarvis/db/*` queries bind values with `?` parameters | Values are bound everywhere. A few modules interpolate a *column/identifier* (not user values) via an f-string -- `calendar_provider.py:484`, `security/privacy.py:296`, `core/planner_service.py:235`; those are narrowed to a fixed identifier and were reviewed as not injection surfaces. |
| No secrets in source, docs, logs, test output | `.env` and `llm.env` gitignored; runtime data under `~/.jarvis-forge` out of tree | `git ls-files` shows no `.env`; audit scripts used canaries and never printed them |
| Web/email/model/tool output is untrusted | Model-proposed actions go through the permission engine; the model never bypasses it | `planner.py` proposes, `orchestrator` gates; specs 26.2 |

## Defects found and fixed

### 1. Diff-apply could escape its validated target (P0) — FIXED

`jarvis/tools/local_coder.py` parsed a diff's header text by hand. A header with a
`<TAB>timestamp`, a delete of an untracked file, a rename, a mode change or a
`120000` symlink all slipped past that parse — the last one created a real
symlink pointing at `/etc/passwd` in a probe.

**Fix:** every target is validated with `git apply --numstat -z` (git's own path
decoder, which handles C-quoted octal, tab timestamps, rename and unicode forms),
the `--summary` is checked to allow only `create mode 100644`/`100755`, and any
delete/rename/mode-change is refused. **Verified:** 12 attack vectors all refused
with the tree intact; a legitimate edit and a new file still apply; a partially
invalid patch leaves the tree unchanged. Tests: `tests/test_local_coder.py`.

### 2. n8n consequential workflow ran without its own approval (P1) — FIXED

The handler passed `confirmed=spec.risk.requires_confirmation` — its *static* risk
level — to the adapter's own gate, so a consequential workflow ran on a stale or
unrelated approval, and with two confirmations outstanding one approval covered
both. **Fix:** the handler queries the permission engine for an approved record
naming this exact tool (`policy.confirmation_for_tool`), and the orchestrator
tags the tool context with the confirmation id it is executing under.
**Verified:** `tests/test_n8n_integration.py` — a call with no such record is
refused and reaches no endpoint; a call with one runs.

### 3. Reading an email marked it read (P1) — FIXED

`read_email` is declared READ, but the IMAP provider fetched `(RFC822)`, which
sets `\Seen` — merely looking at a message changed its state. **Fix:**
`BODY.PEEK[]`. **Verified:** `tests/test_email_calendar.py` pins the exact
command the provider sends.

### 4. A team plan approved for one project could run against another (P1) — FIXED

The plan stored against a confirmation did not name its directory, so a resume
carrying a different `path` ran and auto-merged there. **Fix:** the plan stores
its path; a different path is refused `409`. **Verified:**
`tests/test_coding_team_route_p9.py::test_a_resume_cannot_retarget_the_plan_at_a_different_project`.

### 5. Approval held by a refused close / failed save reported as done (P1) — FIXED

Two native-UI paths claimed success on a refusal (a held browser close cleared
the page; a failed flow save said "Saved"). **Fix:** both check the real outcome.
**Verified:** clean release build; the logic is a direct outcome check.

## Design properties confirmed, not defects

- **Approval re-checks refusal gates.** `pre_execute_check` re-runs parameter
  validity, device existence/permission/reachability, the filesystem and home
  guards, and revocation immediately before execution. It deliberately does not
  re-run the risk classifier (that CONFIRM is what the user answered).
- **Health labels are evidence-built.** `/ai/providers` performs no live call; a
  "Verified" badge is invalidated when the tested base URL or model changes.
  Route health is in-memory and clears on restart (recorded as a P2 limit).
- **Interop never over-claims.** `authenticated` is always reported from what was
  actually proven, never asserted.
- **Service discovery fingerprints LM Studio** rather than trusting port 1234.

## Residual risks (open, with severity)

1. **Permission grant has no product route (P2).** `PermissionEngine.grant()`
   exists but no API route exposes it; the standing-grant downgrade in
   `evaluate()` is therefore unreachable in production. Not exploitable — a
   capability nobody can invoke — but dead security surface worth removing or
   wiring deliberately.
2. **Route-health ledger is in-memory (P2).** A verified provider that dies reads
   "No route observations yet" after a backend restart while the persisted badge
   still says "Verified" until re-tested or reconfigured.
3. **READ tier is not side-effect-free everywhere (P3).** `capture_screen` and
   `take_screenshot` write PNGs; `read_clipboard` executes `pbpaste`. By design,
   but "READ" should not be read as "no side effects".
4. **`get_location_summary` returns `ok=True` with `verification=FAILED` (P3).**
   The project's convention for an unavailable reading; a caller keying on `ok`
   alone could treat it as success.
5. **Empty declared `writes` disables the team's ownership check (P2).** A plan
   whose task declares no writes skips the write-ownership assertion in
   `jarvis/coding/integration.py`.
6. **17 unlabeled pickers and several icon-only controls (P3, accessibility).**
   Listed in `VANTAGE_FEATURE_REGISTRY.md`.

## What this audit did not cover

- Live exploitation of the phone companion against a real handset; the pairing,
  cert-pinning and allowlist paths are covered by tests, not by a device run.
- A third-party penetration test. This is an internal review by the engineering
  session that built the fixes; see the independent-review note in the acceptance
  report for who re-checked what.
