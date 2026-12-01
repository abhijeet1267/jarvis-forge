# V33 stable candidate — Campaign 4 (2026-12-01)

**Source:** `44ae395`. **Artifact:** `dist/Vantage-0.2.0.dmg`
sha256 `a08ab9b5bd210e727193c340971a572494328213753920b788f5208d8b4277ff`.
**Immutable store:** `releases/v33/44ae395/a08ab9b5…77ff/`.
**Supersedes (does not delete):** `5214b1d` / `69d33535…c87a76` (preserved).

## What this candidate adds over 5214b1d
Campaign 3+4 source: NL mission runner (`plan_from_goal`→AgentTeam), artifact
crash-recovery `reconcile()`, atomic binary write + suffix credential scrub,
cross-process claim evidence, typed CSV/XLSX import + formula-injection fix,
capability registry, service discovery, Swift Anywhere→`/context/transform`.

## Verified on THIS artifact
| Check | Result |
|---|---|
| Provenance (inside DMG) | revision=44ae395, working_tree=clean |
| codesign --verify --strict | ok (ad-hoc, NOT notarized) |
| Packaged acceptance | revision=44ae395, runtime_mode=acceptance, 200 |
| R01 | candidate→REFUSED, unset→candidate→REFUSED, production→ALLOWED |
| package integrity + manifest contract | 9 passed |
| candidate-records agree | 11 passed (after sync) |

## NOT verified / BLOCKED_EXTERNAL
- Native GUI journeys (Swift builds; screens exist: DeveloperTeam, CreateStudio,
  Research, VoiceOperatorV2, MissionControl; live GUI drive needs owner session).
- Production-schema migration (R19) — needs isolated representative copy (owner auth).
- AI Studio authenticated inference: **AI Studio IS present** (`AI Studio.app`,
  `studio_api.py` :17801, `Server: StudioAPI/2`) but every API path 401s — needs a
  scoped credential.
- Live ActionMesh authenticated delegation: live :57121 returns 401 — needs scoped credential.
- Live voice: needs Microphone + Speech Recognition permission (owner).

## Install
Not installed. Production `8e8108a` untouched (411/115, integrity ok). Install
requires owner authorization naming digest `a08ab9b5…77ff`.
