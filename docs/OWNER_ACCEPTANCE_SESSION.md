# Owner Acceptance Session — V33 (Campaign 7, 2026-12-02)

**One session, precise steps.** Everything below that can be done by automation
is done and evidenced. This lists only what genuinely needs you.

> The previously-accepted candidate `10bb8ab` (`3513a4d5…b54e`) is now **stale by
> source**: campaign-7 fixed real defects (interop redirect credential leak,
> sentence-budget propagation, a task-add misroute, an empty-workspace `list_directory`,
> an orphaned companion gateway). A fresh candidate is being cut from current
> HEAD; its digest is recorded in `releases/` and in step 5 once built. Do not
> install `10bb8ab`.

## What is already verified (no action needed)

| Area | Status | Evidence |
|---|---|---|
| Production isolation (4-layer guard) | VERIFIED | candidate/unset→REFUSED, production→ALLOWED on the frozen bundle; native-isolation test now **runs** (was silently skipping), 6 passed |
| Credential subprocess scrub | VERIFIED | 11 credential-boundary tests |
| **Interop redirect / credential leak** | **VERIFIED fixed** | a local 302 previously forwarded the `Authorization` header off-machine; now refused (`tests/test_interop_transport_deadline_p9.py`) |
| **Interop total + sentence deadline** | **VERIFIED** | trickling body/delayed headers/slow connect all return in ≈1 s; sentence budget now caps the wait |
| **Orphaned companion gateway** | **VERIFIED fixed** | a SIGKILLed backend left it 7+ h on :8766; now exits in 0.63 s |
| Cross-process approval claim | VERIFIED | atomic SQL claim, 10W/10L |
| Migration (synthetic) | VERIFIED | content hash preserved, idempotent, rollback re-migrates |
| **Live autonomous mission (V34)** | **VERIFIED** | NL goal → 3 tasks in worktrees, **measured 3.533 s overlap**, dependency order held, immutable acceptance spec 5/5 unchanged |
| DOCX / PPTX / XLSX / Canvas | VERIFIED | 54 passed |
| Grounded research citations | VERIFIED | citations re-read; insufficient-evidence honest |
| **Native view rendering** | **VERIFIED (13 views)** | Home/AI Workspace/Conversations/Developer Studio/Mission Center/Approvals/Voice/Anywhere/Create Studio/Research/Devices/Connections/Settings render headlessly (real PNGs) |
| **Native interaction (offscreen)** | **VERIFIED** | 10 new button-closure checks + 16 v27 checks pass; deny proves the held write did NOT run; cancel sticks; honest-refusal branches |
| Owner Acceptance Center | VERIFIED | `/acceptance/center` returns real per-item status (ok/action_required/blocked_external/unknown) |
| Production data | UNTOUCHED | `8e8108a` installed |

## What needs the owner — exact steps

### 1. (Optional) Live voice acceptance
- Screens: Vantage → **Voice Operator**.
- Grant macOS **Privacy & Security → Microphone** and **Speech Recognition** → *Vantage*.
- Expected: mic "authorized", speech "available"; state Idle→Listening. Speak "what requires my approval".
- If declined: voice stays BLOCKED_EXTERNAL; everything else works. The acceptance center reports the permission as `unknown`/`action_required`, never "granted".

### 2. Live AI Studio inference — **BLOCKED_EXTERNAL (architectural)**
- AI Studio is running at `http://127.0.0.1:17801` (`StudioAPI/2`) but every API path returns **401**.
- **Honest finding:** the interop layer has *no secure credential store* — `jarvis/api/interop_routes.py` deliberately never accepts or stores a credential. Supplying one is not a matter of pasting a token: a secure store must first be designed and accepted. This is why AI Studio-specific inference is BLOCKED_EXTERNAL, not merely owner-gated. Do **not** paste a token in chat.
- LM Studio on :1234 already works as a local provider, so the product is usable without this.

### 3. Live ActionMesh delegation — **BLOCKED_EXTERNAL (architectural)**
- ActionMesh at `http://127.0.0.1:57121` (`AMP/1.0`) returns **401**; same missing-secure-store reason as AI Studio.
- Unauthenticated contract, discovery and graceful-absence behaviour are VERIFIED; Vantage runs fully without it.

### 4. (Optional) Interactive GUI participation
- The view layer renders headlessly and the interaction path is proven offscreen (L4). A real click/type into the running app needs a seat at the machine.
- If you want it: launch the candidate, exercise Home → AI Workspace → Create Studio, report anything wrong.

### 5. (Only if you want to install) Candidate approval
- Candidate: built from current HEAD; see `releases/v33/<head>/<digest>/`.
- Installing replaces production `8e8108a`; requires you to **name the exact digest**.
- Procedure: `docs/PHASE8_INSTALL_PROCEDURE.md` (backup-then-swap, `install_app.sh`; rollback via `rollback_vantage.sh`).
- Not done automatically.

### 6. (Only if you want production-schema migration acceptance)
- Synthetic migration is verified. Migrating a **real** isolated copy of the production DB needs your authorization to copy it to a scratch path. Not done automatically.

## Release decision for this candidate
**CONDITIONAL GO** — release-critical safety, transport, migration (synthetic),
native rendering + interaction, live V34 mission, package identity and
independent security review are accepted. Remaining gaps are the explicitly
optional live integrations (voice, authenticated AI Studio/ActionMesh, which is
architecturally blocked) and live GUI interaction. **GO does not authorize
installation** — that needs step 5 explicitly.
