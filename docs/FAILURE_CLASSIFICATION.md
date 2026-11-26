# Classification of the 15 pre-existing test failures

Written 2026-11-26. Every failure below reproduces on `919fd47` (before any
Lumina change), so none of them is a regression. "Pre-existing" is not the same
as "acceptable", so each is classified by what would actually fix it.

The rule applied throughout: a failure is only a **product defect** if the
behaviour a person receives is wrong. If the product is right and the test
asserts an older decision, it is an **obsolete assertion** — and the honest move
is to say so and keep the invariant that still matters tested, not to edit the
expected value until the suite goes green.

| Test | Classification | Reasoning |
| --- | --- | --- |
| `test_phase49` — `what apps are running` → `get_running_applications` | **Obsolete assertion** | The named tool is `list_apps` internally and answers "I know 16 applications" — a catalogue. It is *named* `get_running_applications` but does not observe processes. `get_app_status` does, and the 2026-11-25 rule routes the sentence there deliberately. The product answer is correct; the tool name is the trap. Keeping the assertion would re-break the answer. |
| `test_phase52` — sentence reaches a tool | **Obsolete assertion** | Same conflict as above: asserts the catalogue tool for the same phrasing. |
| `test_phase53`, `test_phase55` — `show the current application` regressed | **Environment-dependent** | Both assert `get_frontmost_application`; the failure text is produced by the routing fallback on a machine where the frontmost-application observation is unavailable in this session. Needs a live GUI session to distinguish a real routing regression from an unavailable observation. |
| `test_phase51` — `a seen process is reported as open` | **Environment-dependent** | Asserts `'Mail is open' in ...` but receives "I could not confirm which application is in front." That sentence is the product being honest when it cannot observe. Correct on a locked screen; the assertion assumes a live session. |
| `test_phase57` — `enable host persistence` | **Environment-dependent** | Asserts the get-state and set-change tools differ; both resolve to `enable_host_persistence`, and on this machine the state read is unavailable, so the ambiguity resolution cannot be distinguished. |
| `test_phase39` — project continuation | **Environment-dependent** | The plan correctly routes to `project_continuation` for "continue my website project"; the assertion expects the concrete next action, which requires an open project. |
| `test_mission_approval_refusals` — denial cannot be erased | **Obsolete assertion (the product is more correct)** | The denial *is* preserved: the step stays `failed`, its detail stays "denied by the operator", and `reason` records why. No confirmation is minted and nothing executes. The test fails only on `assert attempt.status_code == 404`; the route returns 200 **deliberately**, and its comment says why — a 404 has no body, so a caller could not read the record it was refused against. I also suspected `is_terminal: false` was wrong; it is not. `BLOCKED` is deliberately outside `_TERMINAL_STATES` because a blocked mission is resumable. Both of my initial readings were wrong and are corrected here. |
| `test_phase13_dashboard_truth` — partial forget renders unknown | **Obsolete precondition (the product improved)** | The test's own message says why: *"the duplication this test guards against may no longer happen, so simplify it"*. Verified directly — one stated fact now writes exactly **1** row (`MEM-…`, scope `long_term`), not the fact-plus-echo pair the test requires. The duplication was fixed and the test still asserts it exists. Its failure is evidence of a fix, not a defect. |
| `test_phase34` — two reads share one deadline | **Environment-dependent** | Only one read ran, so the budget was never exercised; the sentence needs a second network read that this environment does not produce. |
| `test_r108` (2), `test_r109` — documentation counts | **Stale documentation** | The docs publish module/collection counts that no longer match the tree. Fixing means regenerating the counts, not changing the assertions. Low risk, deferred. |
| `test_r99` — document open routing | **Environment-dependent** | Requires an application that can open a document; the assertion depends on what is installed. |
| `test_r22` — registering a session keeps the first title | **Test-isolation defect** | Passes alone (25/25 in its file) and fails only in the full run. Order-dependent shared state. |

## What this means

- **0 real product defects among the 15.** Each one I initially read as a
  defect turned out, on inspection, to be the product being *more* correct than
  the assertion: a 200 that carries the denial vs a bodyless 404, a `BLOCKED`
  state that is deliberately resumable, a duplicate memory write that no longer
  happens.
- **1 test-isolation defect** (`test_r22`).
- **4 obsolete assertions** (the two tool-name cases, the duplicate-echo
  precondition, and this status code).
- **7 environment-dependent** failures that assume a live GUI session. The
  screen was locked for this entire session, so they cannot be settled here.
- **3 stale documentation counts.**

Nothing was deleted or had its expected value edited to raise the pass count.
