# Native navigation consolidation plan

From the audit worker (a7c2f1ca4138a3592, 101 tool calls). The worker could not
write its file — its worktree was read-only — so the lead wrote it up and
verified the count independently: **54 nav items**, matching the worker's
figure. (A first independent count said 55; the extra "case" was prose from a
comment my regex caught, so the worker's 54 stands.)

## Current shape — 8 groups, 54 items

| Group | Count | Members |
|---|---|---|
| Workspace | 3 | today, home, briefing |
| Command Centre | 3 | command, voiceOperator, planner |
| Projects & Missions | 7 | codingWorkflow, workspaces, doctor, missions, approvals, attentionCenter, steer |
| Intelligence | 6 | memory, research, artifacts, browser, capture, documents |
| Mac Operator | 9 | control, desktop, desktopOperator, reality, smartfiles, parallelworld, tower, safety, autonomy |
| Productivity | 9 | clipboard, work, people, activity, automation, flows, studio, skills, goals |
| System | 8 | providers, capabilities, devices, connections, google, mcp, preferences, settings |
| Diagnostics | 9 | vantageDoctor, assurance, undo, egress, recovery, evolution, passports, shadow, operator_ |

The owner's target is roughly seven: Chat, Live, Create, Developer, Knowledge,
Workspace, Devices, with Activity and Settings global.

## The risk that matters

**Every NavItem is also reachable via ⌘K** (UniversalSearch filters `allCases`),
so removing a nav entry does not orphan a screen. But 31 items have no other
dedicated button or card, and five have handoffs that would break:

| Item | Why it is risky |
|---|---|
| `flows` | six handoffs, incl. `FlowRuntime.attach` auto-navigation on a parked approval |
| `command` | Anywhere palette `.conversation` outcome, palette history hits, Home "continue" |
| `capture` | palette "show inbox", Today/Briefing `captureID` payloads, static `pendingFocus` |
| `planner` | Briefing's `prefill` handoff plus six TodayView calls |
| `memory` | palette memory hits, `MemoryContextBadge`, Settings link |

Deleting the `voiceOperator` or `codingWorkflow` cases breaks
`--verify-navigation` **at compile time**.

## What to merge first

**`desktopOperator` into `desktop`** — one Desktop Control entry. Neither has any
`go()`/`openScreen`/`destination` reference, test, or verification reference;
both exist only in ContentView's switch, and ⌘K still reaches each by title.

That is the safe first step. Each later merge should name the handoffs it
touches before it is made — this file lists them so nobody has to rediscover
them.
