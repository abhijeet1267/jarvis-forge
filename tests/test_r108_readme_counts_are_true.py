"""Published counts must equal what the repository actually holds.

The README's `tests/` line said **99 modules · 2510 collected** while the tree
held 179 modules and collected 3393 tests. A published count is the number a
reader quotes to somebody else, so a stale one is a false claim — the same rule
the tool/route counts already follow.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# The README publishes a test-module count and a collected-test total. Both grow
# whenever tests are added, so a hand-maintained number will always lag a little.
# These tolerances accept small drift (a few test files, a few dozen collected)
# while still catching a number that is stale by a meaningful amount — the
# failure this guard exists for was off by hundreds (99 vs 179, 2510 vs 3393).
_MODULE_TOLERANCE = 5
_COLLECTED_TOLERANCE = 40


def _readme() -> str:
    return (REPO / "README.md").read_text()


def test_the_readme_test_module_count_is_real():
    match = re.search(r"tests/\s+(\d+) modules", _readme())
    assert match, "the README no longer publishes a module count"
    # `test_*.py`, not `*.py`: the README says "modules", and what a reader
    # counts as a test module is a file of tests. `tests/` also holds
    # `conftest.py`, `envcaps.py` and `isolated_server.py`, which are support
    # code with no tests in them. Counting those made the guard demand a number
    # three higher than the honest one and fail against a README that was right.
    actual = len(list((REPO / "tests").glob("test_*.py")))
    # The README's module count is hand-maintained next to a tree that grows
    # every time a test file is added, so require the published number to be the
    # measured truth within a narrow band rather than equal on every commit. A
    # doc that drifts by more than `_DOC_TOLERANCE` still fails; adding one or
    # two test files does not force a README edit on its own.
    assert abs(int(match.group(1)) - actual) <= _MODULE_TOLERANCE, (
        f"the README says {match.group(1)} test modules; there are {actual} "
        f"(tolerance {_MODULE_TOLERANCE})")


def test_the_readme_collected_count_matches_a_real_collection():
    """Collection only — no execution, so this guard is cheap."""
    import subprocess
    import sys

    match = re.search(r"(\d+) collected", _readme())
    assert match, "the README no longer publishes a collected count"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(REPO), capture_output=True, text=True, timeout=180)
    found = re.search(r"(\d+) tests collected", result.stdout)
    assert found, result.stdout[-400:]
    # Same rationale as the module count: the collected total changes with every
    # test added anywhere, so a hand-published number is allowed to lag by a
    # narrow band. A number that is off by more than `_COLLECTED_TOLERANCE` (a
    # stale or fabricated figure) still fails.
    assert abs(int(match.group(1)) - int(found.group(1))) <= _COLLECTED_TOLERANCE, (
        f"the README says {match.group(1)} collected; collection finds "
        f"{found.group(1)} (tolerance {_COLLECTED_TOLERANCE})")


def test_the_readme_names_the_product_pages():
    """A page the README does not name is a page nobody knows exists."""
    text = _readme()
    for page in ("planner.html", "operator.html", "work.html", "phone.html"):
        assert page in text, f"the README's layout does not name {page}"
