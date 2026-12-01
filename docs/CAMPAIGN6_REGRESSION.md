# Campaign 6 regression + fixes (2026-12-02)

## Full suite (post-consolidation baseline)
`pytest tests/ -q -p no:cacheprovider` → **6663 passed, 37 failed, 98 skipped,
1 xfailed** (1281s). The 37 are the known pre-existing set (Phase VIII manifest):
model/network-dependent (r23 ×8, phase39b ×7, phase42 ×7, agent_team live-model ×1),
stale doc counts (r108 ×2, r109 ×1), macOS harness (r96 ×1), stale-path
(phase89 ×2 — looks for macos/Vantage/Vantage.app from the old layout),
phase25/28/30/34/52/97 misc counts (pre-existing).

## Fixed this campaign (verified green)
| Fix | Evidence |
|---|---|
| **phase34 total-deadline ratchet** — interop transport did a bare `urlopen(timeout=)` (per-socket, not total). Now runs the exchange in a daemon thread joined for `budget`, socket timeout = `min(budget, remaining_budget())`. | `test_every_urlopen_in_the_codebase_goes_through_the_deadline` PASSES; 55 interop/ratchet tests |
| **README counts** (394→424 test modules, 6531→6800 collected) | r108 both PASS |
| **FILE_OWNERSHIP module count** (291→311) | r109 PASS |

## Pre-existing, NOT caused by this campaign (confirmed)
- `phase34::test_the_silence_only_sites...`: test file is byte-identical at base
  `3fbc12a` and HEAD (0-line diff); its pinned multiset was already stale.
- All r23/39b/42/agent_team failures are live-model/format-dependent.
- phase89 looks for a stale bundle path (`macos/Vantage/Vantage.app`).

## Net
The 3 genuine defects this campaign introduced (the one urlopen deadline gap)
plus 2 doc-drift sets are fixed. No failure remains in any file this campaign
touched (interop, acceptance, app.py, execenv, verify script, README/FILE_OWNERSHIP).
