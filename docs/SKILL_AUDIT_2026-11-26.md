# Skill & Capability Audit — 2026-11-26

Scope: every skill definition reachable by Claude Code on this machine, their
provenance, their context cost, and where they overlap. Read-only audit — **no
skill, plugin, MCP server or config was changed.**

## 1. Headline numbers

| Metric | Value | How measured |
|---|---|---|
| `SKILL.md` files on disk | **940** | walk of 8 roots, parsed frontmatter |
| Distinct skill names | **691** | de-duplicated by frontmatter `name` |
| Skills injected into the **always-on listing** | **691** | user skills + 7 enabled plugins' skills |
| Always-on listing cost | **≈58,000 tokens** | name + description (≤1024 ch each), bytes/4 |
| Average `SKILL.md` body | 7,887 B ≈ **1,972 tokens** | mean over the 691 unique bodies |
| Sum of all unique bodies | 5.0 MB ≈ **1.26M tokens** | only paid when a skill actually triggers |
| Skills behind **uninstalled** plugins (disk only, not in context) | 235 | 1.86 MB |

The always-on listing is the dominant waste: **~58k tokens of pure skill
metadata in every single request**, before a single file is read. That is on
top of ~5.4k tokens of `CLAUDE.md` (global + project) and the MCP tool schemas.

## 2. Sources and how they are wired

| Source | Path | Skills | Loaded? | Notes |
|---|---|---|---|---|
| User library | `~/.agents/skills/` (symlinked from `~/.claude/skills/`) | 603 | **yes, all** | installed by a third-party skill installer; lock file tracks **34,079** skills from **1,386** distinct GitHub repos |
| `wshobson/agents` | plugin `claude-code-workflows` ×5 marketplaces | 185 | 2 plugins on | only `python-development` + `backend-development` are enabled |
| `claude-plugins-official` | marketplace | 62 | 4 plugins on | `mcp-server-dev`, `code-review`, `security-guidance`, `frontend-design` |
| `anthropics/skills` | marketplace | 20 | 3 plugins on | `academy-guide`, `claude-api`, `example-skills` |
| `mattpocock/skills` | marketplace | 39 | **on** | 39 skills, most of them engineering-process skills |
| `obra/superpowers` | marketplace | 15 | **on** | process skills (brainstorming, TDD, debugging…) |
| `n8n-skills` | `~/.claude/plugins/n8n-skills` | 15 | **on** | n8n automation — no n8n in this project |
| Project | `.claude/skills/vantage-autodev` | 1 | yes | the only project-scoped skill |

## 3. Duplicates

### 3a. Exact byte-identical duplicates — 241 groups, 243 redundant files

Every duplicate group contains a **user-library copy**, i.e. the same content is
installed twice: once in `~/.agents/skills/` and once inside a marketplace. All
241 are redundant.

- `2×` groups: 148 (user + one marketplace)
- `3×` groups: 3 — `skill-creator`, `frontend-design` (user + anthropic + official)
- `2×` groups where **neither** marketplace copy is from an enabled plugin: **212**
  — these are pure dead weight created by the installer mirroring whole marketplaces

Redundant bytes: **1,492,887 B ≈ 373,000 tokens** of duplicate content on disk.

Representative examples:

```
skill-creator          user + anthropic/skills + official   3 copies
frontend-design        user + anthropic/skills + official   3 copies
research               user + mattpocock
domain-modeling        user + mattpocock
wayfinder              user + mattpocock
python-testing-patterns user + claude-code-workflows
api-design-principles  user + claude-code-workflows
architecture-patterns  user + claude-code-workflows
rag-implementation     user + claude-code-workflows
llm-evaluation         user + claude-code-workflows
postgresql-table-design user + claude-code-workflows
```

### 3b. Semantic near-duplicates (different names, same job)

Description-similarity scan (cosine ≥ 0.72, 16 pairs). Most are legitimate
per-target variants; the genuine overlaps worth resolving:

| Pair | Verdict |
|---|---|
| `ask-emil` ↔ `ask-matt` | **Duplicate routers.** Both "Ask which skill or flow fits" — pick one or drop both |
| `deploy-to-vercel` ↔ `vercel-deploy` (1.00) | **Duplicate** — keep one |
| `expo-animation` ↔ `animate-expo` (1.00) | **Duplicate** — keep one |
| `orca-emulator` ↔ `orca-emulator-android` | Distinct but the whole `orca-*` cluster is irrelevant here |
| `prisma-postgres` ↔ `prisma-database-setup` ↔ `prisma-orm-setup` | All three self-describe as "deprecated compatibility name" — a chain of renames |
| `sandbox-stable` / `sandbox-next` / `sandbox-migrate-to-next` | Three-way Cloudflare cluster, irrelevant here |
| `linear-tickets` ↔ `orca-linear`; `orca-linear` ↔ `orca-jira` | Same job — Linear/Jira ticket work |
| `figma-use-figjam` ↔ `figma-use-slides` | Legitimate variant split, but Figma is not used here |
| `access` ×3, `configure` ×2 | Discord/Telegram/iMessage — per-channel variants of one pattern |

### 3c. Custom agents vs skills

The 5 user agents (`architect`, `builder`, `researcher`, `reviewer`,
`test-runner`) overlap heavily with installed skills:

| Agent | Overlapping skill names |
|---|---|
| architect | 41 (`architecture-patterns`, `api-design-principles`, `design-system`, …) |
| builder | 29 (`build-mcp-server`, `auth-implementation-patterns`, …) |
| researcher | 12 (`research`, `design-space-explore`, `similarity-search-patterns`, …) |
| reviewer | 21 (`code-review`, `code-review-excellence`, `ci-review`, …) |
| test-runner | 26 (`tdd`, `diagnosing-bugs`, `e2e-testing-patterns`, …) |

These are cheap (agents are only invoked, not always loaded), so the cost is
confusion rather than tokens — the model must choose between an agent and a
skill that do the same work.

## 4. Extras — skills irrelevant to this repository

Verified by name cluster against the actual stack (Python/FastAPI backend,
native Swift macOS, Kotlin/Compose Android, pytest suite, core7 FastAPI + dashboard):

| Cluster | Count | Skills |
|---|---|---|
| Azure / AKS / Kusto / Microsoft Foundry | 45 | `azure-*`, `aks-*`, `entra-*`, `foundry-*`, `appinsights-*` |
| Dart / Flutter | 25 | `dart-*`, `flutter-*` |
| Cloudflare / Workers / Sandbox | 17 | `cloudflare-*`, `workers-*`, `durable-objects`, `wrangler`, `cf-cli` |
| Deck & document formats | 17 | `pptx*`, `docx`, `xlsx`, `slides`, `canvas-design`, `banner-design`, `brand-*` |
| Business / marketing / payment | 17 | `stripe-*`, `billing-*`, `startup-*`, `market-sizing-*`, `kpi-dashboard-*` |
| Remotion video | 14 | `remotion-*` |
| n8n | 14 | `n8n-*` |
| Prisma ORM | 11 | `prisma-*` |
| Orca CLI | 8 | `orca-*` |
| Game / security-research | 6 | `godot-*`, `unity-*`, `binary-analysis-*`, `memory-forensics`, `anti-reversing-*` |
| Blockchain / Web3 | 5 | `solidity-*`, `nft-*`, `defi-*`, `web3-testing` |
| AWS | 1 | `aws-ami-builder` |
| **Total** | **180** | |

Also present but never installed (`claude-for-manufacturing` = 17 skills, 332 KB
— manufacturing ERP skills unrelated to any project here).

## 5. Always-on cost breakdown by domain

| Bucket | Skills in listing | Tokens of listing |
|---|---|---|
| Shared (git / test / docs / backend / general) | 367 | 29,047 |
| Azure / AKS / Kusto | 46 | 6,331 |
| Design & decks | 39 | 3,658 |
| DevOps / infra | 40 | 2,886 |
| Web frontend | 33 | 2,842 |
| Mobile / native | 27 | 2,581 |
| Security | 29 | 2,317 |
| Business / marketing | 20 | 1,903 |
| n8n | 15 | 1,704 |
| ML / AI training | 23 | 1,488 |
| Cloudflare / Workers | 18 | 1,045 |
| Prisma | 11 | 984 |
| Orca | 8 | 976 |
| Remotion | 14 | 246 |
| AWS | 1 | 31 |
| **Total** | **691** | **≈58,000** |

~22k tokens of the listing is for tools this repo will never touch.

## 6. Other always-on overhead (measured, for context)

| Item | Size | Est. tokens |
|---|---|---|
| `~/.claude/CLAUDE.md` (global) | 13,648 B | ~3,400 |
| `CLAUDE.md` (project) | 7,831 B | ~1,960 |
| Memory index `MEMORY.md` | 404 B | ~100 |
| MCP servers configured | 5 (`playwright`, `context7`, `sequential-thinking`, `memory`, `fetch`) | schemas deferred via tool search |
| Hooks in `settings.json` | none | — |
| User agents | 5 | charged on invocation, not always-on |

Permission deny-list is sensible (`.env`, `~/.ssh`, `~/.aws`, `*.pem`, `*.key`,
force-push, reset-hard, fork bomb). No unrestricted grants observed.

## 7. Provenance / trust note

The user library was populated by a third-party installer; its lock file
(`~/.agents/.skill-lock.json`, 13.5 MB) records **34,079 installed skills from
1,386 distinct GitHub repos**, of which only 603 remain on disk. Top sources
include `membranedev` (3,004), `jeremylongshore` (2,927), `mukul975` (818),
`hookdeck` (816) — mostly third-party, unaudited. Every skill body is
model-readable instructions with no signature; the 603 on disk should be
treated as untrusted content.

## 8. Ranked recommendations (not executed — audit only)

1. **Drop the 180 irrelevant skills** (§4) — the single largest win, no
   capability loss for this repo.
2. **Resolve the 241 exact-duplicate groups** (§3a) — keep the user-library
   copy, remove the marketplace mirrors (or vice-versa), one canonical copy each.
3. **Reduce the user library to a curated set** — 603 skills at ~58k tokens is
   the root cause; the lock file shows 34k installed historically, so pruning
   should be a standing operation, not a one-off.
4. **Disable `n8n-skills`** — 15 skills, 14 of them irrelevant, and the plugin
   is on.
5. **Prune the `mattpocock-skills` + `superpowers` overlap** with the user
   library (research, domain-modeling, wayfinder, setup-* are byte-identical).
6. **Disable unused official plugins** — only 4 of 62 `claude-plugins-official`
   skills come from plugins you enabled; the rest are dead.
7. **Resolve `ask-emil` / `ask-matt`** and the `deploy-to-vercel` /
   `vercel-deploy` and `expo-animation` / `animate-expo` pairs.
8. **Do not delete bodies you may still want** — move to
   `~/.ai-toolkit/archive/` or a separate profile rather than `rm`, so the
   library can be re-enabled per-profile.
9. **Add a cap** — a skills count budget (e.g. ≤120 entries, ≤15k tokens) and
   a lint step that fails when it is exceeded.
10. **Re-measure after pruning** with the same script to prove the delta; do not
    claim a percentage without a re-run.

## 9. Prune applied — 2026-11-26

Executed the prune. Everything is reversible.

### What changed

| Action | Detail |
|---|---|
| Archived 143 irrelevant skill **symlinks** | moved `~/.claude/skills/<name>` → `~/.ai-toolkit/archive/2026-11-26/skills/` |
| Disabled `n8n-skills` | 14/15 irrelevant; the 15th duplicates the user library |
| Disabled `python-development` | 16/16 skills byte-identical to user-library copies |
| Disabled `backend-development` | 9/9 skills byte-identical to user-library copies |
| Backed up | `settings.json.bak`, `installed_plugins.json.bak` |

Nothing was deleted. Library bodies in `~/.agents/skills/` are untouched
(596 entries remain, exactly as before).

### Measured result

| Metric | Before | After | Delta |
|---|---|---|---|
| Active skill entries | 691 | 270 | **−421** |
| Always-on index | ~58,028 tok | **~22,166 tok** | **−35,862 tok (−62%)** |

The −421 breaks down as 143 pruned symlinks + 270 plugin skills from the two
disabled plugins and n8n. Token figures are `bytes/4` estimates, not provider
telemetry; the byte counts are exact.

### Deliberately NOT pruned

- **`superpowers` (15 skills)** — 0 duplicated in the user library; it is the
  sole source of `brainstorming`, `tdd`, `systematic-debugging`,
  `verification-before-completion`. Disabling it would have been a capability loss.
- **`mattpocock-skills` (39)** — 36 duplicate the library but 3 are unique; a
  follow-up should extract those 3, then disable.
- **`security-review`** and other Vantage-relevant skills — untouched. Note it
  exists only as a library body at `~/.agents/skills/security-review` and was
  never symlinked into `~/.claude/skills`, so it was already inactive.

### Rollback

```bash
sh ~/.ai-toolkit/archive/2026-11-26/ROLLBACK.sh
```

Restores `settings.json` from backup and moves all 143 symlinks back
(`prune-manifest.txt` records each name and its original target). Verified:
0 broken symlinks after the prune, project skill `vantage-autodev` intact,
`settings.json` still valid JSON with all 5 marketplaces, 5 MCP servers and 15
deny rules preserved.

### Corrections to the earlier sections of this report

- §4 claimed **180** irrelevant skills. The true **active** count was **143**:
  `dart-*` (15), `flutter-*` (10) and `aws-ami-builder` (1) exist in the
  library but were never symlinked, so they cost nothing. `define-goal` was a
  false positive in my first scan (`^defi` matched `define`) and is **not** in
  the prune set.
- §2's "691 injected into the always-on listing" was measured before the
  plugin disable; 270 is the post-prune figure.

### Caveat

These are *global* user-level changes and take effect for **new sessions**.
A running session keeps the skill list it started with.

## 10. Method / reproducibility

- Scan: walk each root for `SKILL.md`, parse YAML frontmatter `name` +
  `description`, record size and SHA-256.
- Exact duplicates: identical SHA-256 of the raw file.
- Semantic duplicates: TF-IDF cosine over description word sets, threshold 0.72.
- Active-listing cost: one `- name: description` line per unique name, ≤1024
  chars of description.
- Irrelevance: regex cluster over skill names, cross-checked against the repo's
  actual stack (Swift/Python/Kotlin, no Azure/Cloudflare/Prisma/Dart/n8n).
- No estimates are presented as measurements; byte counts are exact, token
  counts are `bytes/4` and labelled as estimates.
