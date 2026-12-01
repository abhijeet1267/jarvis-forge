"""A candidate touches NOTHING under the live profile — not even a log file.

Independent review finding I-R-01 (2026-12-01): importing ``jarvis.api.app``
calls ``logging_setup.setup_logging()`` -> ``Settings.ensure_dirs()`` at *module
import*, before the FastAPI lifespan guard. A candidate process pointed at the
live profile therefore created the profile directory and a ``jarvis.log`` before
being refused at startup. The token was never read, but writing to the live
profile's filesystem is still a breach of "a candidate must not reach
production".

The fix guards ``Settings.ensure_dirs`` — the one method every stateful path
(database, log, skills, goals, journal, pairing/TLS stores) goes through — with
``assert_profile_safe(self.home, resolve_profile())`` before it creates anything.

Why every test here runs in a SUBPROCESS: the suite's own ``conftest`` sets the
``JARVIS_TEST_CONTROL`` marker, and ``check_home`` refuses live-profile access
from a controlled (pytest) process. That guard is correct, but it means an
in-process test cannot reproduce the *real* scenario — a normally-launched
candidate app is not a test process. Each test therefore starts a fresh
interpreter with the control marker absent, redirects ``Path.home`` to a temp
directory, and checks that ``ensure_dirs`` refuses a candidate and never creates
the directory. Mutation-verified: remove the ``assert_profile_safe`` call in
``Settings.ensure_dirs`` and the candidate cases flip to ALLOWED with the live
directory created.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# A probe run with the test-control marker absent (a normal launch), a fake
# operator home, and a chosen VANTAGE_RUNTIME_MODE. It prints one line:
#   RESULT=<ALLOWED|REFUSED(Type)> LIVE_EXISTS=<bool>
_PROBE = r"""
import sys, pathlib, os
sys.path.insert(0, sys.argv[1])
base = pathlib.Path(sys.argv[2]).resolve()
pathlib.Path.home = classmethod(lambda cls: base)
os.environ.pop("JARVIS_TEST_CONTROL", None)          # a normal launch, not a test
os.environ.pop("VANTAGE_RUNTIME_MODE", None)
_live = base / ".jarvis-forge"
if sys.argv[3] != "__unset__":
    os.environ["VANTAGE_RUNTIME_MODE"] = sys.argv[3]
os.environ["JARVIS_HOME"] = str(_live)
from jarvis.config import Settings
try:
    Settings(home=str(_live), api_token="", auth_enabled=False,
             scheduler_enabled=False).ensure_dirs()
    ok = "ALLOWED"
except Exception as e:
    ok = f"REFUSED({type(e).__name__})"
print(f"RESULT={ok} LIVE_EXISTS={_live.exists()}")
"""


def _run_probe(tmp_path: Path, mode: str) -> tuple[str, bool]:
    operator = tmp_path / "operator"
    operator.mkdir()
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, str(REPO), str(operator), mode],
        capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(operator)},
    )
    out = result.stdout.strip()
    # Surface a probe crash as a test failure with its stderr, not a parse error.
    assert "RESULT=" in out, f"probe did not run: out={out!r} err={result.stderr[-400:]!r}"
    verdict = out.split("RESULT=", 1)[1].split(" ", 1)[0]
    exists = "LIVE_EXISTS=True" in out
    return verdict, exists


def test_declared_candidate_is_refused_and_creates_nothing(tmp_path):
    verdict, exists = _run_probe(tmp_path, "candidate")
    assert verdict.startswith("REFUSED"), f"candidate was not refused: {verdict}"
    assert exists is False, "declared candidate created the live profile directory"


def test_undeclared_process_is_refused_and_creates_nothing(tmp_path):
    """No VANTAGE_RUNTIME_MODE from a plain checkout resolves to development,
    which is ALSO refused the live profile — the same protection applies."""
    verdict, exists = _run_probe(tmp_path, "__unset__")
    assert verdict.startswith("REFUSED"), f"undeclared process was not refused: {verdict}"
    assert exists is False, "undeclared process created the live profile directory"


def test_production_is_allowed_to_create_its_profile(tmp_path):
    verdict, exists = _run_probe(tmp_path, "production")
    assert verdict == "ALLOWED", f"production was wrongly refused: {verdict}"
    assert exists is True, "production did not create its profile directory"


def test_import_of_logging_setup_does_not_create_a_candidate_live_profile(tmp_path):
    """End-to-end of the actual import path: importing logging_setup must not
    create the live profile for a candidate."""
    operator = tmp_path / "operator_import"
    operator.mkdir()
    live = operator / ".jarvis-forge"
    probe = (
        f"import sys; sys.path.insert(0, {str(REPO)!r});"
        "import pathlib;"
        f"pathlib.Path.home = classmethod(lambda cls: pathlib.Path({str(operator)!r}));"
        f"import os; os.environ['JARVIS_HOME'] = {str(live)!r};"
        "os.environ['VANTAGE_RUNTIME_MODE'] = 'candidate';"
        "os.environ.pop('JARVIS_TEST_CONTROL', None);"
        "import jarvis.logging_setup"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True,
        cwd=str(REPO), env={"PATH": "/usr/bin:/bin", "HOME": str(operator)},
    )
    assert not live.exists(), (
        "importing jarvis.logging_setup created the candidate's live profile "
        f"(stdout={result.stdout!r} stderr={result.stderr[-300:]!r})")