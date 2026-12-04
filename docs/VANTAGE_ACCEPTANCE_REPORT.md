# Vantage acceptance report — 2026-12-04

Run against this checkout (`main`). Unit/integration suite, packaged acceptance,
independent review, and the freeze state. Exact commands and results only.

## Test suite

Command: `JARVIS_HOME=$(mktemp -d) .venv/bin/python -m pytest -q
-p no:cacheprovider tests/`

- Full run 1 (before the isolation/ActivityView fixes):
  **4 failed, 6890 passed, 59 skipped, 1 xfailed in 1386.92s**.
  The four failures were all diagnosed and fixed:
  1. `test_a_keyless_loopback_card_is_configured…` — a test-isolation leak:
     `test_phase45` loads an `llm.env` into the process-wide `os.environ`, and a
     leaked `JARVIS_LLM_BASE_URL` legitimately outranks a saved selection. The
     autouse fixture now restores the LLM environment (`2a8de33`).
  2. & 3. two `tests/test_r85_macos_screen_models_match_the_server.py` failures —
     `ActivityView` lacked the server's `granted` outcome (`cfa935a`), and the
     device-icon check still looked for a helper renamed in `44ba90f`
     (`2a8de33`).
  4. `test_no_code_changed_between_the_manifest_and_head` — **expected**: real
     code has landed since the frozen `c3bdedf`, so the packaged bundle is stale
     and must be rebuilt. This is the freeze gate, not a regression.
- Full run 2 (after the fixes and the two independent-review fixes): see
  `build/artifacts/VANTAGE_FINAL_ACCEPTANCE.json` / `.log`.

Per-file checks after each fix (all green):
- 237 passed, 4 skipped — n8n, planner, tool-integrity and r85 suites together.
- 65 passed — `tests/test_n8n_integration.py` (including the new route-approval
  test, which fails without the fix).
- 38 passed — package integrity, immutable releases, mirror, bundle resolution,
  packaged identity.

## Skip attribution

59 skips in the full suite, every one with a stated prerequisite. They are
grouped and attributed in `docs/VANTAGE_SKIP_ATTRIBUTION.md` (the earlier
97-skip stream includes live-backend and packaged-bundle tests that now run
because a backend is up and a bundle exists; this run's 59 are enumerated there).
No skip was converted from a failure, and no assertion was weakened to move a
test into the skip column.

## Independent review

A separate agent that wrote none of the code was asked ten adversarial
questions. Its first two attempts produced no tool calls and fabricated
findings (invented SHAs and URLs); both were discarded. The third
(`general-purpose`, 101 real tool calls) produced a substantive review:

| Claim checked | Verdict |
|---|---|
| Diff-apply refuses delete/rename/mode-change/symlink | PASS (file:line cited) |
| Cancelled job stops dispatching | PASS |
| Team plan bound to its project | PASS |
| Keyless loopback usable; 9Router still keyed | PASS (`loopback: True True` / `9router: False False`) |
| Email read does not set `\Seen` | PASS (`BODY.PEEK[]`) |
| n8n needs an approval naming the tool | **FAIL**, one path: the API route took a body flag → fixed `5973ea4` |
| Native UI outcome checks | **PARTIAL**: flow save fixed; failed browser close still claimed success → fixed `5973ea4` |
| Audit docs accurate | **FAIL**: three overstated claims → corrected `8f8ee4d` |

The two real code FAILs and the three doc FAILs are fixed and re-tested.

## Gates

The specification gates G03–G20 are tracked in `docs/PHASE7_GATE_MATRIX.md`.
This campaign touches three of them:

| Gate | State after this campaign |
|---|---|
| G03 real code generation | VERIFIED — live worker fixed a real bug in 9.92 s |
| G12 providers | PARTIAL — LM Studio proven; AI Studio/ActionMesh blocked on owner credentials; first-run keyless bug fixed |
| G20 independent acceptance of the package | **PENDING REBUILD** — the current bundle predates real code changes; packaged acceptance re-runs after the freeze rebuild |

## Honest limits

- GUI interaction was not scripted (a production instance is running); native
  findings are code-path defects plus a clean release build.
- AI Studio, ActionMesh, notarization and an Android build remain owner-blocked.
- A packaged DMG is not byte-reproducible; its digest names the artifact, not a
  recipe.
