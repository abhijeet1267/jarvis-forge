# Package verification — P6

How to prove that a `Vantage.app` you are about to ship is the code in HEAD,
not a snapshot of some earlier commit. The automated half lives in
`tests/test_package_integrity.py`; this document is the manual end-to-end run
the lead performs on the artifact.

The failure this exists to prevent is real and was measured. A bundle can be
byte-complete — every library present, the app launches, `/health/identity`
answers "healthy" — while its packaged `jarvis/` source predates a security fix
the checkout already contains. Nothing in the running app says so. Only a check
that compares the *bundle's* source and stamp against HEAD catches it.

## The stale-bundle trap (read first)

There are **two** bundles on a development machine, and only one is shippable:

| Path | What it is | Ship it? |
|---|---|---|
| `<repo>/Vantage.app` | The bundle the release path assembles and signs | **Yes — this one** |
| `macos/Vantage/Vantage.app` | An old hand-built dev bundle; its checkout is dirty and it is stale by design | **Never** |

`macos/Vantage/Vantage.app` exists because `assemble_app.sh` writes there when
run *without* being staged to the repo root, and because it was once assembled
by hand. Its `BUILD_PROVENANCE.txt` is a lie in both fields: measured
2026-11-30 it read `revision=6c84551, working_tree=dirty`, far behind HEAD. If a
DMG is packaged from it, the installer ships dev code with no relationship to
the release. **Always package the repo-root bundle and pass it explicitly with
`build_dmg.sh --from-app <repo>/Vantage.app`.** `--from-app` also verifies the
signature of exactly the bytes it will ship, so the DMG cannot be a rebuild that
silently differs from what was verified.

## The current on-disk candidate — read the stamp, do not trust a filename

`build/artifacts/release-candidate/` can contain a bundle/DMG that **predates the
`fea429a` security fix and must not ship**. Measured this session:

- Earlier in this task the repo-root `Vantage.app` was stamped
  `revision=bfb3489`, and its packaged
  `Contents/Resources/jarvis/tools/local_coder.py` had **0** occurrences of
  `_looks_like_test` — i.e. it predated `fea429a` ("Stop the coding model from
  editing the tests it is graded against").
- During the session the lead **rebuilt** the candidate; it is now stamped
  `revision=fea429a, working_tree=clean` and the packaged `local_coder.py`
  carries the guard (3 occurrences). The DMG grew 106.8M → 112.0M and its
  digest in `release-candidate/README.md` changed accordingly.

The lesson is the inert one: **a candidate's identity is its own
`BUILD_PROVENANCE.txt`, not the directory it sits in or a README's prose.** The
README on disk still said "Source `cfa935a`" while the bundle it described was
stamped `bfb3489`; prose drifts from artifacts. Before shipping, run the checks
below against the actual bundle.

## 1. Build the bundle

```bash
# Produces <repo>/macos/Vantage/Vantage.app, then you move/stage it to the root.
# (Follow docs/RELEASE_AND_BUILD.md and installers/macos/build_dmg.sh for the
# canonical sequence; the point here is that a bundle must be *rebuilt* from
# clean HEAD, not reused.)
git -C <repo> status --porcelain --untracked-files=no   # must be empty (clean tracked tree)
git -C <repo> rev-parse --short HEAD                    # remember this — call it $HEAD
```

The bundle that the app launches must be the repo-root `<repo>/Vantage.app`.
Confirm the repo-root bundle — never `macos/Vantage/Vantage.app`.

## 2. Prove the stamp equals HEAD

```bash
HEAD=$(git -C <repo> rev-parse --short HEAD)
cat <repo>/Vantage.app/Contents/Resources/BUILD_PROVENANCE.txt
# Expect: revision=$HEAD  and  working_tree=clean
grep -qx "revision=${HEAD}" <repo>/Vantage.app/Contents/Resources/BUILD_PROVENANCE.txt \
  && echo "PROVENANCE OK" || echo "STALE — do not ship"
```

A `working_tree=dirty` stamp means the bundle contains uncommitted source; a
release candidate must be built from committed code.

## 3. Prove the critical fix is in the *packaged* source

This is the check that would have caught the stale candidate:

```bash
grep -c "_looks_like_test" \
  <repo>/Vantage.app/Contents/Resources/jarvis/tools/local_coder.py
# Must be > 0. Zero means the bundle predates fea429a. Rebuild.
```

Presence of `_looks_like_test` proves the coding agent in the bundle refuses to
edit the tests it is graded against (`jarvis/tools/local_coder.py`).

## 4. Prove the bundled libraries are present *and importable*

They must exist on disk **and** the bundled interpreter must be able to import
them — presence alone is what the old bug showed can be unreachable.

```bash
SP=<repo>/Vantage.app/Contents/Resources/site-packages
for m in uvicorn docx pptx; do
  [ -d "$SP/$m" ] && echo "present: $m" || echo "MISSING: $m"
done

# Run the bundled interpreter against the bundled site-packages (no network):
PY=$(cat <repo>/Vantage.app/Contents/Resources/python_path.txt 2>/dev/null)
PYBIN=<repo>/Vantage.app/Contents/Resources/python/bin/python3   # if the relocatable runtime was bundled
INTERP=${PYBIN:-${PY:-<repo>/.venv/bin/python}}
"$INTERP" -c 'import sys; sys.path.insert(0, "'"$SP"'"); import uvicorn, docx, pptx; print("imports OK")'
```

Also confirm the staged launcher adds that directory to `sys.path` (this is the
`bfb3489` fix — without it the app dies at `import uvicorn` though the module is
present):

```bash
grep -n "site-packages" <repo>/Vantage.app/Contents/Resources/run.py
# Expect the `_BUNDLED = _HERE / "site-packages"` / sys.path insert logic.
```

## 5. Prove the binary is present and signed

```bash
test -f <repo>/Vantage.app/Contents/MacOS/Vantage && echo "binary present"
codesign --verify --strict <repo>/Vantage.app && echo "signature OK"
```

## 6. Launch on isolated ports and confirm identity

Never launch against the production `:8765` or the default `~/.jarvis-forge`
profile while verifying — that is how "verified on an isolated instance" turns
into a second server on the production port.

```bash
JARVIS_PORT=8899 JARVIS_HOME="$(mktemp -d)" \
  <repo>/Vantage.app/Contents/MacOS/Vantage &   # or `open -n` per platform notes
sleep 5
curl -s http://127.0.0.1:8899/health/identity | python3 -m json.tool
```

Confirm in the response:

- `identity.revision` equals `$HEAD` (the process is running the commit you
  built from; a different value means a stale process or a stale bundle).
- `identity.app_version` matches `macos/Vantage/VERSION`.
- `identity.source_root` points inside the bundle's `Contents/Resources`, not a
  sibling checkout — if it points at a checkout, the app is running dev code,
  not the packaged copy.
- `identity.profile` is the throwaway `JARVIS_HOME` you set, not `~/.jarvis-forge`.
- `fingerprint` is stable across two requests; `instance_id` is identical for
  both (same process answering).

## 7. Package exactly the verified bytes

```bash
./installers/macos/build_dmg.sh --from-app <repo>/Vantage.app
```

`--from-app` re-verifies the signature and packages the already-built bundle, so
the DMG contains the artifact you just checked rather than a fresh compile.

## 8. Run the automated gate

```bash
.venv/bin/python -m pytest tests/test_package_integrity.py -q -p no:cacheprovider
```

- On a machine with `<repo>/Vantage.app` present it asserts all five invariants
  above against that bundle.
- In a source checkout with no bundle it reports **5 skipped** with the reason
  "no built bundle at … — build it …" — this is honest, not a pass: nothing was
  verified because there was nothing to verify.

## Checklist summary

| # | Invariant | Caught by |
|---|---|---|
| 1 | `BUILD_PROVENANCE.txt` revision == HEAD | `test_provenance_revision_matches_head` |
| 2 | `site-packages/{uvicorn,docx,pptx}` present | `test_bundle_ships_the_libraries_it_imports` |
| 3 | packaged `run.py` adds site-packages to sys.path | `test_packaged_launcher_adds_site_packages_to_sys_path` |
| 4 | `Contents/MacOS/Vantage` present and `codesign --verify --strict` passes | `test_bundle_binary_exists_and_signature_verifies` |
| 5 | `_looks_like_test` guard present in packaged `local_coder.py` | `test_critical_security_fix_is_in_the_packaged_source` |

Invariant 5 is the one a previous verification missed: the stale candidate passed
"it launches and reports healthy" while shipping source that predated `fea429a`.