# C7 native acceptance — campaign coverage

Date: 2026-12-02. Branch `main`, HEAD `f07d878` (campaign continues on top). Owner: worker `c7-native`.

This document records what the **real native macOS app sources** were actually
made to do headlessly in this campaign, per screen, with the command that did it
and the exit code observed. It deliberately separates "renders" from "is wired
to the backend", because they are different claims and only the second one can
break silently.

## Honest boundary

* Every render hosts the **real SwiftUI view** compiled from `Sources/**`
  (`build_render.sh` excludes only the `@main` `VantageApp.swift`). No mock view,
  no re-created layout.
* Rendering is **not** interaction. This process has no Accessibility or Screen
  Recording grant and did not take one. Offscreen drawing proves layout and that
  the view talks to a real backend; it does not prove a click lands.
* Interaction checks (L4) instantiate the real `APIClient`/`ConversationService`
  the button closures use and invoke the **exact call the closure invokes**,
  asserting the backend's real effect. Same boundary as
  `render_v27_interaction_check.swift`, which is reused.
* Every backend is a scratch `JARVIS_HOME` on an OS-assigned ephemeral port
  (asserted `!= 8765`), seeded only through real routes, and killed by a `trap`
  on every exit path. Production `:8765` was never bound.

## The ladder

| Level | Meaning |
|---|---|
| L1 | Compiles against the real sources |
| L2 | Renders real SwiftUI: a real PNG with verified non-blank content |
| L3 | Native state + interaction with a controlled (stub) backend |
| L4 | Native interaction against an isolated **real** backend, effect asserted |
| L5 | Packaged `.app` workflow |
| L6 | Owner / device (GUI or hardware grant) |

## Coverage table

Views the campaign names that have **no native SwiftUI type** are listed at the
bottom with the reason — they were not invented.

| Campaign view | Real type (file) | L1 | L2 | L3 | L4 | Evidence PNG | Command |
|---|---|---|---|---|---|---|---|
| Home | `HomeView` (`Views/HomeView.swift`) | ✅ | ✅ | – | – | `build/artifacts/c7-native/home.png` | `run_c7_views_render.sh` (see below) |
| AI Workspace | `CommandCenterView` (`Views/CommandCenterView.swift`) | ✅ | ✅ | ✅ | ✅ | `ai-workspace.png` | render + `run_v27_interaction_check.sh` (Send/Approve/Attention) |
| Conversations | `ConversationSidebar` (`Views/ConversationSidebar.swift`) | ✅ | ✅ | – | – | `conversations.png` | `run_c7_views_render.sh` |
| Developer Studio | `DeveloperTeamView` (`Views/DeveloperTeamView.swift`) | ✅ | ✅ | – | – | `developer-studio.png` | `run_c7_views_render.sh` |
| Mission Center | `MissionControlView` (`Views/MissionControlView.swift`) | ✅ | ✅ | – | ✅ | `mission-center.png` | render + `run_c7_interactions.sh` (cancel) |
| Approvals | `ApprovalsView` (`Views/ApprovalsView.swift`) | ✅ | ✅ | – | ✅ | `approvals.png` | render + `run_c7_interactions.sh` (deny) + v27 (approve) |
| Voice Operator | `VoiceOperatorV2View` (`Views/VoiceOperatorV2View.swift`) | ✅ | ✅ | – | – | `voice-operator.png` | `run_c7_views_render.sh` |
| Anywhere | `AnywherePaletteView` (`Views/AnywherePaletteView.swift`) | ✅ | ✅ | – | – | `anywhere.png` | `run_c7_views_render.sh` |
| Create Studio | `CreateStudioView` (`Views/CreateStudioView.swift`) | ✅ | ✅ | – | ✅ (honest-refusal branch) | `create-studio.png` | render + `run_c7_interactions.sh` (generate) |
| Data Studio | — no native SwiftUI type — | – | – | – | – | — | see "Not built" |
| Research | `ResearchView` (`Views/ResearchView.swift`) | ✅ | ✅ | – | – | `research.png` | `run_c7_views_render.sh` |
| Devices | `DevicesView` (`Views/DevicesView.swift`) | ✅ | ✅ | – | – | `devices.png` | `run_c7_views_render.sh` |
| Connections | `ConnectionsView` (`Views/ConnectionsView.swift`) | ✅ | ✅ | – | – | `connections.png` | `run_c7_views_render.sh` |
| Settings | `SettingsView` (`Views/SettingsView.swift`) | ✅ | ✅ | – | – | `settings.png` | `run_c7_views_render.sh` |
| Owner Acceptance Center | — no native SwiftUI type — | – | – | – | – | — | see "Not built" |

`✅ (honest-refusal branch)` for Create Studio Generate means: the scratch
backend has no model provider configured, so the route answered `ok:false` with
a non-empty reason and an empty path — the contract the screen relies on. The
`ok:true` branch (a real `.docx` written) is covered by
`tests/test_generative_routes.py` against a stubbed core, not by this harness.

## Exact commands and results

### L2 — render every renderable screen

```
bash macos/Vantage/IntegrationHarness/run_c7_views_render.sh build/artifacts/c7-native
```
Exit **0**. One compile of `Sources/**` + `render_c7_views.swift`, one scratch
backend, one process per view. The renderer exits non-zero if the PNG is blank
(< 3 distinct quantised sample colours), fails to encode, or fails to write.

Observed per-view (from the run log; the renderer's own distinct-colour count):

| view | distinct sample colours |
|---|---|
| home | 42 |
| ai-workspace | 49 |
| conversations | 4 |
| developer-studio | 22 |
| mission-center | 27 |
| approvals | 17 |
| voice-operator | 19 |
| anywhere | 39 |
| create-studio | 19 |
| research | 25 |
| devices | 33 |
| connections | 56 |
| settings | 47 |

Independently re-measured with Pillow (`/tmp/c7_pixel_check.py`, a throwaway
verification script, not part of the repo), which also confirms PNG dimensions
(2× retina: 2360×2000, palette 1800×1240):

```
ai-workspace.png   2360x2000  distinct_sample_colours=85
anywhere.png       1800x1240  distinct_sample_colours=56
approvals.png      2360x2000  distinct_sample_colours=66
connections.png    2360x2000  distinct_sample_colours=76
conversations.png  2360x2000  distinct_sample_colours=27
create-studio.png  2360x2000  distinct_sample_colours=34
developer-studio.png 2360x2000 distinct_sample_colours=34
devices.png        2360x2000  distinct_sample_colours=73
home.png           2360x2000  distinct_sample_colours=51
mission-center.png 2360x2000  distinct_sample_colours=38
research.png       2360x2000  distinct_sample_colours=35
settings.png       2360x2000  distinct_sample_colours=62
voice-operator.png 2360x2000  distinct_sample_colours=22
```

All 13 are non-blank by both measurements. The low count for `conversations`
(27 downsampled / 4 at the renderer's 60×60 quantisation) is the sparse sidebar
column on a plain background — real content, but a flat surface by design.

### L4 — interaction checks (C7 additions)

```
bash macos/Vantage/IntegrationHarness/run_c7_interactions.sh
```
Exit **0**. 10/10 checks PASS. Observed output:

```
PASS  deny: the backend minted a real pending confirmation for the seed  [pending=1 ...]
PASS  deny: the confirmation names the path it would write  [path=.../ws/c7ix_94874_283419.txt]
PASS  deny: the backend accepted the denial  [decision=BLOCK  reply=Understood - cancelled. Nothing was changed.]
PASS  deny: it left the pending list  [pending_now=0]
PASS  deny: the held write did NOT run  [path_exists=false  path=.../c7ix_94874_283419.txt]
PASS  mission: a real mission was created  [id=MIS-1ff5b47a6162  state=draft]
PASS  cancel: the backend reports the mission cancelled  [state=cancelled]
PASS  cancel: it stuck on a fresh read  [state=cancelled]
PASS  cancel: a repeated cancel is an idempotent no-op  [state=cancelled]
PASS  generate: ok:false gives a non-empty reason and no path  [reason=no model endpoint is configured ...]
===== ALL C7 INTERACTION CHECKS PASSED =====
```

What each proves:

* **Approvals Deny** (`ApprovalsView`'s Deny button → `api.resolveConfirmation
  (id, approve:false, sessionId:"native")` → `POST /confirm/{id}?approve=false`):
  the held consequential write is **blocked** — the target file does not exist
  afterwards. A status string alone would not distinguish "denied" from "denied
  but ran anyway", so the file-absence assertion is the real proof.
* **Mission Center Cancel** (`MissionControlView`'s "Cancel mission" button →
  `api.post("/missions/{id}/cancel", body:nil)`): the mission state is
  `cancelled` on a fresh independent `GET`, and a repeated cancel is a documented
  idempotent no-op (`MissionService.transition`: `current == target` returns the
  mission unchanged), not an error. The view hides the button for terminal
  missions; the backend is deliberately repeat-safe. (The first run of this
  check asserted a 409 refusal; it failed with `second cancel was accepted`,
  which is the documented behaviour, so the assertion was corrected to the
  idempotent contract — not weakened to hide a defect.)
* **Create Studio Generate** (`CreateStudioView`'s "Generate report" →
  `api.post("/generative/document", ...)`): with no model configured, the
  honest-refusal branch is asserted (`ok:false`, non-empty reason, empty path, no
  file). The `ok:true` branch is not forced here.

### L4 — reused v27 interaction check (AI Workspace + Approvals approve)

```
bash macos/Vantage/IntegrationHarness/run_v27_interaction_check.sh
```
Exercises `ConversationService.send` (`POST /command`), `APIClient.resolveConfirmation(approve:true)`
(`POST /confirm/{id}`), and `POST /attention/ack`. Exit **0**, 16/16 PASS
(re-run 2026-12-02 against a scratch backend on an ephemeral port). The
decisive assertions: the approved write **landed on disk** at the path the
backend named, with the approved content read back; the attention item reports
`acknowledged=true` on a fresh read.

## Not built / not exercised, and why

* **Data Studio** — there is no native SwiftUI type by this name. The
  data-studio *pipeline* exists only on the backend (`jarvis/data/importers.py`,
  consumed by `jarvis/design/sheets.py`); `docs/GATE_MATRIX_FINAL.md` lists
  "native Data Studio live" as `PARTIAL / BLOCKED_EXTERNAL (GUI)`. There is no
  screen to render, so no PNG is produced and no level above L1 is claimed.
* **Owner Acceptance Center** — the backend route `GET /acceptance/center`
  (`jarvis/api/acceptance_routes.py`) is real and tested (33 tests), but the
  native app has **no consumer** — `grep -rn "acceptance/center" macos/` finds
  nothing. It is reachable only over HTTP/dashboard today. No view exists to
  render, so it is not on the ladder.
* **Conversations** — the `ConversationSidebar` renders, but its row-click
  handlers edit/delete conversations; no isolated-backend interaction check was
  added for it in this pass. L2 only.
* **Voice Operator live audio** — microphone/Speech is a TCC grant this process
  must not take; live capture is `BLOCKED_EXTERNAL` (owner step), reflected in
  `docs/OWNER_ACCEPTANCE_SESSION.md`.
* **L5 (packaged app) and L6 (owner/device)** — out of scope for this headless
  pass. L5 is covered by the release pipeline / packaged-acceptance evidence in
  `docs/GATE_MATRIX_FINAL.md`; L6 needs the owner.
* **Create Studio `ok:true` generation** — needs a model provider in the scratch
  backend; only the honest-refusal branch was driven here. Covered by
  `tests/test_generative_routes.py` (stubbed) for the write path.

## Where this leaves each view

Every campaign view that exists natively is at **L2**, verified by a real
non-blank PNG under `build/artifacts/c7-native/`. Four reach **L4**: AI Workspace
(Send/Approve/Attention via v27), Approvals (Deny via C7 + Approve via v27),
Mission Center (Cancel via C7), Create Studio (honest-refusal Generate via C7).
Data Studio and Owner Acceptance Center have no native view and therefore no
level; they are genuinely absent screens, not untested ones.
