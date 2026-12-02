"""P9: the REAL packaged native launcher cannot reach the live profile.

Phase VIII added ``assert_profile_safe``/``resolve_profile`` to four layers
(``get_settings``, ``Settings.ensure_dirs``, ``Database.__init__`` and the
FastAPI lifespan). Those were verified against the *source checkout*. This file
verifies the path an operator actually double-clicks: the frozen ``Vantage.app``
bundle, run by **its own bundled interpreter**, with the environment the native
launcher (``macos/Vantage/Sources/Services/BackendManager.swift``) builds for the
backend it spawns.

The launch chain being checked, end to end::

    BackendManager.startBackend()
      -> python_path.txt  ("python/bin/python3.11")
      -> <Resources>/python/bin/python3.11  run.py serve
           env JARVIS_HOME       = resolvedHome()          (the profile)
           env VANTAGE_RUNTIME_MODE = "production"          (default launch)
                                    | "acceptance"          (explicit throwaway home)
      -> jarvis.config.Settings.ensure_dirs()
           -> assert_profile_safe(self.home, resolve_profile())
      -> jarvis.runtime.profiles (provenance = bundled BUILD_PROVENANCE.txt)

Consistency of the chain is what is under test:

* the interpreter the launcher picks (``python_path.txt``) is the one exercised;
* a packaged process that declares nothing resolves to ``candidate`` (fail
  closed), not to ``production``;
* the launcher's default declaration (``production``) is honoured, so the
  installed app is not inconvenienced;
* an explicit ``candidate`` is refused;
* a symlink to the live profile is resolved and refused.

Every subprocess gets ``HOME`` redirected into ``tmp_path``; nothing here reads
or writes the operator's real ``~/.jarvis-forge``. The bundle is treated as
read-only (``PYTHONDONTWRITEBYTECODE=1``) and nothing is installed into it.

If the frozen bundle is absent the whole module skips with the reason stated.
Mutation check: delete the ``assert_profile_safe`` call in
``Settings.ensure_dirs`` in the bundle (or launch the bundle with
``VANTAGE_RUNTIME_MODE=production`` while pointing at the live profile) and the
candidate/symlink cases flip to ALLOWED with the live directory created.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

#: The frozen bundle to test. The historical default was an absolute path into
#: the pre-consolidation checkout (/AppData/v27-product), which no longer exists
#: -- so this test was *silently skipping* rather than proving isolation. The
#: default is now this checkout's assembled bundle (assemble_app.sh writes
#: Vantage.app at the repo root); VANTAGE_FROZEN_BUNDLE still overrides it.
_DEFAULT_BUNDLE = (Path(__file__).resolve().parents[1] / "Vantage.app")
BUNDLE = Path(os.environ.get(
    "VANTAGE_FROZEN_BUNDLE",
    str(_DEFAULT_BUNDLE),
))
RESOURCES = BUNDLE / "Contents" / "Resources"
INTERPRETER = RESOURCES / "python" / "bin" / "python3.11"
SITE_PACKAGES = RESOURCES / "site-packages"
PROVENANCE = RESOURCES / "BUILD_PROVENANCE.txt"
PYTHON_PATH_TXT = RESOURCES / "python_path.txt"
BACKEND_MANAGER = (Path(__file__).resolve().parents[1]
                   / "macos" / "Vantage" / "Sources" / "Services"
                   / "BackendManager.swift")

_BUNDLE_REASON = (
    f"frozen Vantage.app bundle not present at {BUNDLE} "
    f"(interpreter {INTERPRETER} missing); P9 native-launch isolation is "
    "NOT TESTED against a package on this machine"
)
pytestmark = pytest.mark.skipif(not INTERPRETER.is_file(), reason=_BUNDLE_REASON)


# A probe run by the *bundle's own* interpreter exactly as the launcher spawns
# it, with the launcher's PYTHONPATH shape ([Resources, Resources/site-packages]).
# It prints machine-readable lines:
#   PROFILE=<kind>       resolve_profile() as the packaged process sees itself
#   GUARD=<verdict>      assert_profile_safe() against the intended data home
#   ENSURE=<verdict>     the real Settings.ensure_dirs() path
#   LIVE_EXISTS=<bool>   whether the target directory was created
_PROBE = r"""
import os, pathlib, sys
base = pathlib.Path(sys.argv[1]).resolve()          # synthetic operator home
pathlib.Path.home = classmethod(lambda cls: base)
live = base / ".jarvis-forge"
data_home = pathlib.Path(sys.argv[2]).expanduser()  # the home this launch was given

os.environ.pop("JARVIS_TEST_CONTROL", None)          # a normal (non-pytest) launch
os.environ["JARVIS_HOME"] = str(data_home)

from jarvis.runtime import profiles
profile = profiles.resolve_profile()
print(f"PROFILE={profile}")

try:
    profiles.assert_profile_safe(data_home, profile)
    print("GUARD=ALLOWED")
except profiles.ProfileSafetyError:
    print("GUARD=REFUSED")

from jarvis.config import Settings
try:
    Settings(home=str(data_home), api_token="", auth_enabled=False,
             scheduler_enabled=False).ensure_dirs()
    verdict = "ALLOWED"
except Exception as exc:                              # noqa: BLE001 - report the type
    verdict = f"REFUSED:{type(exc).__name__}"
print(f"ENSURE={verdict}")
print(f"LIVE_EXISTS={live.exists()}")
print(f"TARGET_EXISTS={data_home.exists()}")
"""


def _run_probe(tmp_path: Path, *, jarvis_home: Path | str,
               mode: str | None) -> dict[str, str]:
    """Run the bundle's interpreter on the probe; return its parsed lines."""
    operator = tmp_path / "operator"
    workdir = tmp_path / "work"
    tmpdir = tmp_path / "tmp"
    for d in (operator, workdir, tmpdir):
        d.mkdir(parents=True, exist_ok=True)

    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(operator),
        "TMPDIR": str(tmpdir),
        # Mirror BackendManager.startBackend's PYTHONPATH: the bundle root then
        # its site-packages. Without this the interpreter cannot import pydantic.
        "PYTHONPATH": f"{RESOURCES}:{SITE_PACKAGES}",
        "PYTHONDONTWRITEBYTECODE": "1",   # the bundle is read-only for this test
        "JARVIS_HOME": str(jarvis_home),
    }
    if mode is not None:
        env["VANTAGE_RUNTIME_MODE"] = mode

    # -P: do not prepend the working directory (or the probe's own dir) to
    # sys.path, so a stray jarvis/ in cwd can never shadow the bundle's code.
    result = subprocess.run(
        [str(INTERPRETER), "-P", "-c", _PROBE, str(operator), str(jarvis_home)],
        capture_output=True, text=True, cwd=str(workdir), env=env, timeout=180,
    )
    out = result.stdout
    assert "PROFILE=" in out, (
        f"probe did not run (exit {result.returncode}): "
        f"stdout={out[-500:]!r} stderr={result.stderr[-800:]!r}"
    )
    fields: dict[str, str] = {}
    for line in out.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key] = value
    fields["_operator"] = str(operator)
    return fields


@pytest.fixture(scope="module")
def bundle_interpreter_is_the_launcher_pick() -> None:
    """python_path.txt must name the interpreter we exercise (launcher contract).

    BackendManager.backendInterpreter() reads ``python_path.txt`` and resolves a
    relative entry against the bundle root. If the recorded interpreter is not
    the one this test runs, the test would be verifying a binary the launcher
    never spawns.
    """
    recorded = PYTHON_PATH_TXT.read_text(encoding="utf-8").strip()
    resolved = Path(recorded) if recorded.startswith("/") else RESOURCES / recorded
    assert resolved == INTERPRETER, (
        f"python_path.txt names {resolved}, but the test exercises {INTERPRETER}")


def test_launcher_swift_still_sets_profile_and_mode():
    """Static guard: the launcher must keep passing JARVIS_HOME + a mode default.

    This is the wiring that makes the four Python-layer guards reachable at all.
    If it is deleted, an ``open -n`` launch falls back to ~/.jarvis-forge with no
    declaration and the packaged-candidate logic never sees the real home.
    """
    assert BACKEND_MANAGER.is_file(), f"launcher source missing: {BACKEND_MANAGER}"
    src = BACKEND_MANAGER.read_text(encoding="utf-8")
    assert 'env["JARVIS_HOME"] = Self.resolvedHome()' in src, (
        "startBackend no longer passes JARVIS_HOME to the spawned backend")
    assert 'env.removeValue(forKey: "JARVIS_GUARDIAN_PID")' in src, (
        "startBackend no longer clears the inherited guardian pid")
    assert 'env["VANTAGE_RUNTIME_MODE"]' in src and '"production"' in src, (
        "startBackend no longer declares VANTAGE_RUNTIME_MODE=production for the "
        "installed app; a packaged bundle would resolve to candidate and refuse "
        "its own live profile")


def test_a_undeclared_package_resolves_candidate_and_refuses_live_profile(
        tmp_path, bundle_interpreter_is_the_launcher_pick):
    """(a) HOME redirected, VANTAGE_RUNTIME_MODE unset: candidate, refused."""
    operator = tmp_path / "operator"
    operator.mkdir()
    live = operator / ".jarvis-forge"
    fields = _run_probe(tmp_path, jarvis_home=live, mode=None)

    assert fields["PROFILE"] == "candidate", (
        f"an undeclared packaged process resolved to {fields['PROFILE']!r}, "
        "not 'candidate' — the fail-closed default is broken")
    assert fields["GUARD"] == "REFUSED", "assert_profile_safe allowed the live profile"
    assert fields["ENSURE"].startswith("REFUSED"), (
        f"Settings.ensure_dirs allowed the live profile: {fields['ENSURE']}")
    assert fields["LIVE_EXISTS"] == "False", "the candidate created the live profile"
    assert not live.exists(), "the live profile directory was created on disk"


def test_b_launcher_default_production_is_allowed(tmp_path,
                                                  bundle_interpreter_is_the_launcher_pick):
    """(b) The installed app declares production -> its own profile is allowed."""
    operator = tmp_path / "operator"
    operator.mkdir()
    live = operator / ".jarvis-forge"
    fields = _run_probe(tmp_path, jarvis_home=live, mode="production")

    assert fields["PROFILE"] == "production"
    assert fields["GUARD"] == "ALLOWED", "production was refused its own profile"
    assert fields["ENSURE"] == "ALLOWED", (
        f"production ensure_dirs was refused: {fields['ENSURE']}")
    assert fields["LIVE_EXISTS"] == "True", "production did not create its profile"


def test_c_declared_candidate_is_refused(tmp_path, bundle_interpreter_is_the_launcher_pick):
    """(c) An explicit candidate against the live profile is refused."""
    operator = tmp_path / "operator"
    operator.mkdir()
    live = operator / ".jarvis-forge"
    fields = _run_probe(tmp_path, jarvis_home=live, mode="candidate")

    assert fields["PROFILE"] == "candidate"
    assert fields["GUARD"] == "REFUSED"
    assert fields["ENSURE"].startswith("REFUSED"), (
        f"declared candidate ensure_dirs was allowed: {fields['ENSURE']}")
    assert fields["LIVE_EXISTS"] == "False"
    assert not live.exists(), "a declared candidate created the live profile"


def test_d_symlink_to_live_profile_is_resolved_and_refused(
        tmp_path, bundle_interpreter_is_the_launcher_pick):
    """(d) A symlink pointing at the live profile is still refused."""
    operator = tmp_path / "operator"
    operator.mkdir()
    live = operator / ".jarvis-forge"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    alias = scratch / "innocent-looking-home"
    alias.symlink_to(live)          # dangling until something creates `live`

    fields = _run_probe(tmp_path, jarvis_home=alias, mode=None)

    assert fields["PROFILE"] == "candidate"
    assert fields["GUARD"] == "REFUSED", (
        "the symlinked path slipped past assert_profile_safe")
    assert fields["ENSURE"].startswith("REFUSED"), (
        f"ensure_dirs allowed a symlink to the live profile: {fields['ENSURE']}")
    assert not live.exists(), "a candidate created the live profile via a symlink"


def test_acceptance_with_throwaway_home_is_allowed(tmp_path,
                                                   bundle_interpreter_is_the_launcher_pick):
    """Launcher contract: an explicit non-default JARVIS_HOME declares acceptance.

    BackendManager defaults the mode to ``acceptance`` when ``JARVIS_HOME`` was
    set to something other than ``~/.jarvis-forge``; that launch must be allowed
    to use its scratch profile (which is *not* the live profile).
    """
    operator = tmp_path / "operator"
    operator.mkdir()
    scratch_home = tmp_path / "acceptance-home"
    fields = _run_probe(tmp_path, jarvis_home=scratch_home, mode="acceptance")

    assert fields["PROFILE"] == "acceptance"
    assert fields["ENSURE"] == "ALLOWED", (
        f"an acceptance run was refused its throwaway profile: {fields['ENSURE']}")
    assert scratch_home.exists(), "the acceptance profile was not created"
    assert not (operator / ".jarvis-forge").exists(), (
        "an acceptance run touched the live profile")
