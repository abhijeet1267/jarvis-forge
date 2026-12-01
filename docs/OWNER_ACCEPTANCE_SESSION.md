# Owner Acceptance Session — V33 candidate

**One session, precise steps.** Everything below that can be done by automation is
already done and evidenced. This document lists only what genuinely needs you.

## What is already verified (no action needed)

| Area | Status | Evidence |
|---|---|---|
| Production isolation (4-layer guard) | VERIFIED | candidate/unset→REFUSED, production→ALLOWED on the frozen bundle |
| Credential subprocess scrub (incl. named DB/registry names) | VERIFIED | 11 credential-boundary tests + independent re-verify on final revision |
| Service-discovery redirect refusal | VERIFIED | redirect fixture not followed |
| Cross-process approval claim | VERIFIED | atomic SQL claim, 10 rounds 10W/10L |
| Migration (synthetic old→new schema) | VERIFIED | content hash preserved, idempotent, rollback re-migrates |
| Real coding + concurrent AgentTeam mission | VERIFIED | 3-worktree mission, measured overlap, immutable spec unchanged |
| DOCX / PPTX / XLSX generation | VERIFIED | reopened with python-docx/pptx/openpyxl; formula-injection inert |
| Grounded research citations | VERIFIED | citations re-read from disk; insufficient-evidence honest |
| New backend: `/acceptance/center`, `/interop/status`, `/interop/services` | VERIFIED | 33 tests; live run shows real per-item status |
| Native view rendering (Home, Devices) | VERIFIED | offscreen harness rendered real PNGs headlessly |
| Packaged candidate | VERIFIED | 3fbc12a, packaged acceptance PASS, R01, integrity, immutable |
| Production data | UNTOUCHED | 8e8108a installed; 411 messages / 115 memories, integrity ok |

## What needs the owner — exact steps

### 1. (Optional) Live voice acceptance
- Screens: Vantage → **Voice Operator**.
- Permission: macOS **Privacy & Security → Microphone** and **Speech Recognition** → enable *Vantage*.
- Why: the voice pipeline is software-verified; live audio capture needs the OS grant.
- Expected: voice panel shows microphone "authorized", speech "available"; the state lane moves Idle→Listening.
- Verify: tap Listen, speak "what requires my approval", see a transcript and spoken reply.
- If declined: voice stays BLOCKED_EXTERNAL; everything else works.

### 2. (Optional) Live AI Studio inference
- Service: **AI Studio** at `http://127.0.0.1:17801` is running (`Server: StudioAPI/2`) but every API path returns **401**.
- Need: a **scoped** AI Studio credential (not the Vantage master token) configured through the app's connection settings — do **not** paste it in chat.
- Expected: `/acceptance/center` `ai_studio` → ok; a model list appears.
- If not provided: AI Studio-specific inference stays BLOCKED_EXTERNAL. LM Studio on :1234 already works as a local provider.

### 3. (Optional) Live ActionMesh delegation
- Service: **ActionMesh** at `http://127.0.0.1:57121` (`AMP/1.0`) returns **401** without a scoped credential.
- Need: a scoped ActionMesh credential configured via Settings → Devices & Integrations.
- Expected: capability discovery returns a list; a safe disposable operation returns a verification receipt.
- If not provided: live authenticated ActionMesh stays BLOCKED_EXTERNAL (unauth-rejection handling is verified).

### 4. (Optional) Interactive GUI participation
- The view layer renders headlessly (proven). What offscreen render does **not** prove is live interaction (clicks/typing into the running app).
- If you want full interaction acceptance: launch the candidate and exercise Home → AI Workspace → Create Studio; report anything that looks wrong.

### 5. (Only if you want to install) Candidate approval
- Candidate: `dist/Vantage-0.2.0.dmg`
- Digest: `6904a384c924bc320d7dbc2ec94284a4af3447677e7c072099cde230fbc883a1`
  (source `3fbc12a`, also preserved at `releases/v33/3fbc12a/6904a384…/`)
- Installing replaces production `8e8108a`; requires you to **name this exact digest**.
- Procedure: `docs/PHASE8_INSTALL_PROCEDURE.md` (backup-then-swap, `install_app.sh`; rollback via `rollback_vantage.sh`).
- Not done automatically.

### 6. (Only if you want production-schema migration acceptance)
- The synthetic migration is verified. Migrating a **real** isolated copy of the production DB needs your explicit authorization to copy it to a scratch path.
- Not done automatically; production was never read for migration.

## Release decision for this candidate

**CONDITIONAL GO** — V33 `3fbc12a` (digest `6904a384…83a1`):
release-critical safety, migration (synthetic), native view-rendering, package
identity and independent security review are accepted. Remaining gaps are the
explicitly-optional live integrations and live interaction above. **GO does not
authorize installation** — that needs step 5 explicitly.
