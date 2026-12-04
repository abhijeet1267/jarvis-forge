# Release vault — V33

## Location and rules

The vault is **in this repository**: `releases/<version>/<source-sha>/<artifact-digest>/`.
For V33 that is `releases/v33/`.

- The **digest directories are git-tracked**: every `README.md`, `SHA256`,
  `RELEASE_MANIFEST.json` and `MAC_PROVENANCE.txt` in them is committed.
- The **DMG binaries are not tracked** (`.gitignore:82 *.dmg`; ~111 MB each).
  When present, they sit inside the same in-repo digest directory as the record
  and exist only on the machine that holds this checkout — a fresh clone has
  records but no binaries.
- **Never overwrite or replace a different artifact under an existing digest
  directory.** A digest directory is immutable once written.
- **A rebuild from the same commit is a NEW digest directory**, never a
  replacement: the DMG embeds build timestamps, so digests are *not*
  reproducible. `releases/v33/<same-sha>/<new-digest>/` is the only correct
  location for a rebuild, and its README must name which digest is the current
  pointer for that source revision.
- `tests/test_immutable_releases_p9.py` enforces the record consistency, the
  binary-hash policy, and pins the exact set of unavailable source revisions.

## Inventory (verified 2026-12-02)

Status definitions:

- **AVAILABLE_VERIFIED** — binary present on disk and its SHA-256 equals the
  directory digest.
- **AVAILABLE_UNVERIFIED** — binary present but hash mismatch. Must never exist;
  the tests fail on it.
- **UNAVAILABLE** — record only; the binary is gone.

| Source revision | Full commit | Digest (directory name) | Binary | Record files |
|---|---|---|---|---|
| `c3bdedf` (**current candidate**, verified 2026-12-04) | `c3bdedf` | `271dc4eaea0289768d0905dfd1dfab7257ff0ff829f16746cc67f7547d51a1b0` | **AVAILABLE_VERIFIED** | README.md, SHA256, RELEASE_MANIFEST.json, MAC_PROVENANCE.txt |
| `10bb8ab` | `10bb8ab0b8a0adbdb7e46cb926beaeab4085a286` | `3513a4d5b9d09b1819b0d274d8e237b4b0d75b4ee3ce4dd9c66bf6b65532b54e` | **AVAILABLE_VERIFIED** | README.md, SHA256 |
| `3907f47` | `3907f478edf57267046664d540d0e0270937574b` | `0027d9e0ba8711ea9ab91eb1bb16d32662354d5e3b52ce4e4f85525265daef31` | **AVAILABLE_VERIFIED** | README.md, SHA256 |
| `3fbc12a` | `3fbc12ace0e96b4cae14e1df968a9e8a69677f93` | `6904a384c924bc320d7dbc2ec94284a4af3447677e7c072099cde230fbc883a1` | UNAVAILABLE | README.md, SHA256, RELEASE_MANIFEST.json, MAC_PROVENANCE.txt |
| `44ae395` | `44ae395d8774800ae4c45ebe4f2671c274dcde10` | `a08ab9b5bd210e727193c340971a572494328213753920b788f5208d8b4277ff` | UNAVAILABLE | README.md, SHA256, RELEASE_MANIFEST.json, MAC_PROVENANCE.txt |
| `5214b1d` | `5214b1dc2c5cf5c3a75a62ab485149ae5ce8d276` | `69d33535a667fdb6333d198fe573249ea822a59103cfa3531dd29cc890c87a76` | UNAVAILABLE | README.md, SHA256, RELEASE_MANIFEST.json, MAC_PROVENANCE.txt |

Unavailable source revisions (pinned in the test as
`EXPECTED_UNAVAILABLE_SOURCES`): **5214b1d, 44ae395, 3fbc12a**. Their DMGs were
lost in the repo consolidation that moved the tree to `/AppData/Vantage`; the
records survive and each was superseded (44ae395 → 3fbc12a → 3907f47 → 10bb8ab,
per the release READMEs).

Known record blemish, preserved as history: `3fbc12a`'s `MAC_PROVENANCE.txt`
reads `revision=44ae395` and `44ae395`'s reads `revision=5214b1d` — each
provenance file appears to lag one campaign behind its directory. The manifests
and READMEs in both directories name the correct source revision. Not corrected:
the vault is immutable.

## Reproduce a verification

```bash
shasum -a 256 releases/v33/10bb8ab/*/Vantage-0.2.0.dmg releases/v33/3907f47/*/Vantage-0.2.0.dmg
.venv/bin/python -m pytest tests/test_immutable_releases_p9.py -q -p no:cacheprovider
```

## Durable mirror (C8-32, 2026-12-02)

The in-repo `releases/` keeps records in git but DMG binaries only on disk, so a
re-clone or repository consolidation can lose them (it did once). A durable,
digest-addressed mirror is kept **outside any checkout** so `git clean`, a
worktree removal, or a re-clone cannot touch it:

- Location: `~/AppData/Vantage-releases/v33/<source-sha>/<digest>/`
  (override with `VANTAGE_RELEASE_MIRROR`). It is not a git repo.
- Populate/refresh: `bash scripts/mirror_release_vault.sh`. It copies each
  AVAILABLE binary + record files, verifies every copy against its digest, is
  idempotent, and refuses to overwrite a different artifact under an existing
  digest (temp → verify → rename).
- Guard: `tests/test_release_mirror_p9.py`.
- Current state (verified on disk): 3 binaries mirrored (5f63515, 10bb8ab,
  3907f47), ~333 MB; the three record-only candidates have no binary to mirror.
