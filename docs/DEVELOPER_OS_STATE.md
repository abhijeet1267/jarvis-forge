# Developer OS — actual state (audited 2026-11-30)

Written by the lead from the audit worker's findings (worker
a1f89ae9cfff60884, 190 tool calls), whose worktree was read-only so it could
not commit them itself. Every claim below was independently re-checked by the
lead with the command noted.

| Capability | Real? | Where | What is missing for daily use |
|---|---|---|---|
| Coding-agent launcher | **Yes, exactly one** | `jarvis/tools/coding_agent.py` launches the real `claude` CLI; risk EXTERNAL, confirmation-gated | No codex/opencode/aider adapter exists |
| Git worktree isolation | **No** | zero `git worktree` references in `jarvis/` or `native/` (verified: no matches) | An agent edits the live checkout |
| Developer Inbox | **No** | no `/inbox` or `/developer` route (verified: 0 matches) | No place for results to land |
| Coding missions | **Partial** | a mission step naming `run_coding_agent` runs, but `requires_confirmation` parks it at `awaiting_approval` | Nothing resumes it automatically — the loop is manual |
| Artifacts | **Partial** | `DesignAssetStore` writes real files and rows | Links to **projects** only; no mission↔artifact reference |
| Build/test evidence | **Partial** | Project Doctor captures exit code + output tail | Transient; tied to no project row or mission |

## The honest verdict

Vantage's "Developer OS" is **nominally present and mostly unused**. What
exists is one confirmation-gated Claude Code launcher plus a directory-scoped
workspace inspector. "Agent orchestration" means in-process tool-owning agents,
not spawned workers. `MissionRunner.run_parallel` appears only in comments — it
has no live caller.

**The parallel agent work in this project is done by the harness, not by
Vantage.** That distinction matters: the claim "Vantage coordinates agent
teams" is not supported by the code today.

## Most important gap, in order

1. A coding mission **parks on approval and nothing resumes it**, so even the
   one working launcher cannot complete a task unattended.
2. **No worktree isolation**, so that agent would edit the live checkout.

Both are small, scoped, and worth doing before claiming this feature. They are
**not** in scope for V32.3's freeze — recorded here so the next session starts
from the truth rather than from the feature's name.
