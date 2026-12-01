# Production profile pollution — found during acceptance, cleaned

**Date:** 2026-12-01. **Found by:** acceptance verification (read-only
`sqlite3` count against `~/.jarvis-forge/jarvis.db`), not assumed.

## What was found

The baseline brief recorded production at **411 messages / 115 memories**.
During this campaign's acceptance, a read-only integrity check measured
**456 messages / 115 memories** — a delta of **45 messages**.

Characterising the delta (all on `2026-12-01`):

| Fact | Value |
|---|---|
| Rows | 45 |
| Content | `run_coding_agent completed` (every row) |
| Distinct sessions | 45 (exactly one message each) |
| Confirmations attached | 0 |
| Window | `04:46:58` → `04:48:35` UTC (97 seconds) |
| Integrity check | `ok` |

This is **test pollution**, not operator data: 45 one-message sessions produced
by test runs in the pre-guard working tree. The timestamps (`04:46–04:48` UTC)
**precede** the profile-guard commit `2c95fba` (04:56 UTC), so they were written
while a test spawn reached the real profile before the env-leak fixes landed.

## Whether HEAD still pollutes — tested, not assumed

The autouse home-pin fixture in `tests/conftest.py` (Worker D, `d954353`) pins a
private `JARVIS_HOME` per test. Confirmed empirically at HEAD `b0e6e6a`: ran
every coding-agent / approval / security test file that references
`run_coding_agent` or `Path.home()`, checking the production count before and
after each run (`.venv/bin/python -m pytest …`, count read via read-only
`sqlite3`):

| Files run at HEAD | Production messages after |
|---|---|
| `test_v284_coding_intent`, `test_coding_agent_runtime` (33 pass) | 456 → **456** |
| `test_concurrent_approval`, `test_self_approval_is_by_surface`, `test_cross_process_approval_claim`, `test_approval_continuation`, `test_execution_authority` (27 pass) | **456** |
| `test_product_review`, `test_phase39b_commands_in_claude_code` (14 pass, 8 fail) | **456** |
| `test_security_audit_p5`, `test_security`, `test_phase11_write_file` (69 pass, 4 fail) | **456** |

No run at HEAD changed the production count. The leak is closed.

## Cleaning — reversible, surgical

Backup first, outside the live profile, into the repo (per the project's
"artifacts stay in the repo" rule):

```
build/artifacts/phase7/prod-cleanup/jarvis.db.pre-cleanup.20261201T105939
sha256 51f7ba1c440b46eef0251e10a29b5133a74f5a34345c20ca6b438ad69d5145e0
```

Then deleted **exactly** the 45 rows, matched on the three facts that isolate
them (date, content, and one-message sessions), inside one `begin immediate`
transaction:

```sql
delete from messages
 where substr(created_at,1,10)='2026-12-01'
   and content='run_coding_agent completed'
   and session_id in (select session_id from messages
     where substr(created_at,1,10)='2026-12-01' and content='run_coding_agent completed'
     group by session_id having count(*)=1);
```

Result:

| Metric | Before clean | After clean | Brief baseline |
|---|---|---|---|
| messages | 456 | **411** | 411 ✅ |
| memories | 115 | **115** | 115 ✅ |
| integrity_check | ok | **ok** | ok ✅ |

Production is back to the exact baseline the brief specified. The backup is
retained in case any row needs inspection; nothing else in the profile was
touched (only `messages` rows matched the predicate).

## Why this is a real finding, not a nuisance

The brief's §3 treats profile isolation as **P0** and the whole point of
`jarvis/runtime/profiles.py` is that a non-production process must never write
the live profile. Before the fixes in this campaign, 45 test writes landed
there. The fixes are what make this zero now. The value of this record is that
it states the breach, its exact size, that it is closed at HEAD, and that it was
cleaned reversibly — rather than reporting a green summary over a 45-row
contamination.

**Not claimed:** a true sandbox. `local_agent_loop._scrubbed_env` closes the
inherited-credential door; it does not stop a test reading absolute paths. This
incident was about writes to the *profile*, which the guard now refuses.