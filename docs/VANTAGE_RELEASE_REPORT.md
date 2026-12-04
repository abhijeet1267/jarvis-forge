# Vantage release report — 2026-12-04

Status of the artifact a person would install. Facts are read from the bundle and
`releases/`, not asserted from memory.

## The honest current state

| Fact | Value |
|---|---|
| Installed app | `/Applications/Vantage.app`, revision **c3bdedf**, running (pid 31194) |
| Frozen release | `releases/v33/c3bdedf/<digest>/` — DMG SHA-256 `271dc4ea…` |
| Source since freeze | **real code changed** — 19 shipped files differ from `c3bdedf` (jarvis, dashboard, macos) |
| Bundle current? | **NO**. `test_no_code_changed_between_the_manifest_and_head` fails on purpose: the artifact predates the code. |
| Signing identity | **none** (`security find-identity` → 0 valid identities) |
| Code signature | ad-hoc; `spctl` rejects it (unsigned, not notarized) |
| Notarization | not possible on this machine (needs a Developer ID cert) |

**The installed DMG is not this code.** It is a real, working, ad-hoc-signed build
of `c3bdedf`; the fixes in this campaign are newer. A person installing it gets
the pre-campaign build. That is stated here rather than glossed: per the
directive, packaging alone is not "released", and a stale artifact is not the
verified implementation.

## What must happen to close the gap (owner decisions)

1. **Freeze + rebuild.** From the final commit, build the native app, assemble the
   bundle, build the DMG, write the manifest, and re-run `verify_packaged_app.sh`
   and the packaged acceptance. This is mechanical and does not need the owner —
   it is done as the last step once the tree stops changing.
2. **Replacing `/Applications/Vantage.app` needs explicit owner authorization.**
   The directive forbids replacing the owner's installed app without it. The
   rebuilt candidate is staged; installing it is the owner's call.
3. **Notarization** needs an Apple Developer ID certificate installed on this
   machine (`security find-identity -v -p codesigning` must show one). Until then
   the build is ad-hoc and Gatekeeper will challenge it on another Mac.
4. **Android** needs a JDK and the Android SDK on this machine; neither is
   installed.

## What this report will carry once the rebuild runs

- Final source revision and the exact commit it was built from.
- DMG path, size and SHA-256.
- The vault entry (`releases/v33/<rev>/<digest>/`) and the mirror copy under
  `~/AppData/Vantage-releases`.
- `verify_packaged_app.sh` result: does the bundle's own binary and bundled
  interpreter answer on a disposable profile.
- The manifest contract result (5 tests) and package-integrity result.

## Standing invariants for the release step

- Never sign with an identity that is not the owner's; with no identity, stay
  ad-hoc and say so.
- Never claim a successful installation when only packaging was verified.
- Never overwrite the installed app without the owner's explicit go-ahead.
- A DMG is not byte-reproducible; its digest identifies the artifact, not a
  build recipe.
