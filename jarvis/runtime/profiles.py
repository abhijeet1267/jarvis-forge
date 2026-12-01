"""Which data profile a process is allowed to touch, decided before it opens one.

The incident this module exists for: a *built but not installed* app binary was
launched with no ``JARVIS_HOME``. ``jarvis.config.data_home`` therefore fell back
to ``~/.jarvis-forge`` -- the operator's live profile -- and the backend it
spawned did the same. Integrity held that time; touching production from a
candidate build is still unacceptable and must be impossible, not remembered.

``jarvis.db.isolation`` already refuses the live profile for a process that has
declared itself *under test* (``JARVIS_TEST_CONTROL``). That covers tests and
diagnostics. It does not cover a packaged app a person double-clicks: that
process declares nothing, so the control guard rightly stands aside. This module
answers the other question -- *what kind of process is this, from runtime
identity that cannot be faked by forgetting to set a variable?*

The answer is deliberately not "is ``JARVIS_HOME`` set?":

* A plain checkout has no shipped build stamp at its root: it is a
  :data:`DEVELOPMENT` process. Using a temporary home with it is fine, and that
  is what the whole test suite and every ad-hoc script do.
* A packaged bundle ships ``BUILD_PROVENANCE.txt`` beside its code (see
  ``jarvis.runtime.identity``). ``__file__`` inside the bundle resolves that
  file, so presence of the stamp is trustworthy bundle provenance. A packaged
  process that has *not* declared itself production is a :data:`CANDIDATE` --
  the fail-closed default, because a built-but-not-installed app is exactly the
  thing that must never reach the live profile.
* An operator or launcher that knows what it is (the installed app, an
  acceptance run, a migration) says so explicitly in ``VANTAGE_RUNTIME_MODE``.
  An explicit declaration wins over provenance, and an unrecognised declaration
  is refused rather than guessed at.

Only the production path is protected by :func:`assert_profile_safe`; a
development, candidate, acceptance or migration process pointed anywhere *other*
than the live profile is allowed. The guard is a no-op for the production kind,
so the installed app is never inconvenienced once it declares itself.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional

#: The production profile's name.
PRODUCTION = "production"
#: A plain source checkout (the test suite, ad-hoc scripts).
DEVELOPMENT = "development"
#: A packaged bundle that has not declared itself production.
CANDIDATE = "candidate"
#: A packaged build under acceptance testing against a throwaway profile.
ACCEPTANCE = "acceptance"
#: A process that is deliberately reading/moving an existing profile.
MIGRATION = "migration"

#: Every value :func:`resolve_profile` may return, and every value an explicit
#: ``VANTAGE_RUNTIME_MODE`` may name.
PROFILE_KINDS = frozenset({PRODUCTION, DEVELOPMENT, CANDIDATE, ACCEPTANCE, MIGRATION})

#: The explicit declaration of what this process is. Unset means "infer from
#: provenance"; set means the launcher is authoritative. Read once per call so a
#: test or a long-lived process that changes it is believed.
RUNTIME_MODE_ENV = "VANTAGE_RUNTIME_MODE"

#: Written beside the shipped code by the bundle builder. Its presence at the
#: resolved package root is bundle provenance (see ``jarvis.runtime.identity``).
PROVENANCE_NAME = "BUILD_PROVENANCE.txt"

#: The directory containing the ``jarvis`` package. For a checkout this is the
#: repository; inside a bundle it is ``Contents/Resources``. The same expression
#: ``jarvis.runtime.identity`` uses to find its stamp, so the two agree on what a
#: bundle is.
_REPO_ROOT = Path(__file__).resolve().parents[2]


class ProfileSafetyError(RuntimeError):
    """Raised before any write, when a non-production process targets production."""


def production_home() -> Path:
    """The operator's live profile, resolved lazily so tests can move ``HOME``."""
    return Path.home() / ".jarvis-forge"


def is_packaged() -> bool:
    """Whether this process is running from a bundle that shipped a build stamp."""
    try:
        return (_REPO_ROOT / PROVENANCE_NAME).is_file()
    except OSError:
        return False


def resolve_profile(environ: Optional[Mapping[str, str]] = None) -> str:
    """The runtime kind of this process.

    An explicit ``VANTAGE_RUNTIME_MODE`` is authoritative; otherwise a bundled
    build is a :data:`CANDIDATE` and a plain checkout is :data:`DEVELOPMENT`.
    An unrecognised declaration raises rather than being silently downgraded --
    a typo must not become a guessed profile.
    """
    env = os.environ if environ is None else environ
    declared = (env.get(RUNTIME_MODE_ENV) or "").strip().lower()
    if declared:
        if declared not in PROFILE_KINDS:
            raise ProfileSafetyError(
                f"{RUNTIME_MODE_ENV}={declared!r} is not a known profile kind "
                f"({', '.join(sorted(PROFILE_KINDS))}); refusing to guess one."
            )
        return declared
    return CANDIDATE if is_packaged() else DEVELOPMENT


def _resolved(value: "Path | str") -> Path:
    """Resolve as far as the filesystem allows.

    Symlinks are the hazard: macOS ``/var`` is ``/private/var``, a user may symlink
    an entire data directory, and ``..`` segments hide behind plain strings. Both
    sides of the comparison go through this, so equality means "the same
    directory", not "the same spelling". A path that does not exist still has its
    parents and ``..`` collapsed.
    """
    path = Path(value).expanduser()
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _is_inside(candidate: Path, parent: Path) -> bool:
    try:
        candidate.relative_to(parent)
        return True
    except ValueError:
        return False


def assert_profile_safe(
    path: "Path | str",
    kind: str,
    *,
    production: Optional["Path | str"] = None,
) -> None:
    """Refuse a non-production process whose data directory is the live profile.

    ``path`` is the data home (or a directory inside it) the caller is about to
    create or open. Raises :class:`ProfileSafetyError` naming the intended kind
    and the resolved path when it is, or lives under, the resolved production
    home and ``kind`` is not :data:`PRODUCTION`. A production process is always a
    no-op -- that is the installed app doing its job.

    ``production`` overrides the live-profile location, for tests that must move
    a fake production tree rather than the real one.
    """
    if kind not in PROFILE_KINDS:
        raise ProfileSafetyError(
            f"unknown profile kind {kind!r}; expected one of "
            f"({', '.join(sorted(PROFILE_KINDS))})."
        )
    if kind == PRODUCTION:
        return

    target = _resolved(path)
    live = _resolved(production if production is not None else production_home())
    if target == live or _is_inside(target, live):
        raise ProfileSafetyError(
            f"refusing to open the live Vantage profile as a {kind!r} process: "
            f"{target} is the production home {live}. A {kind!r} process must use "
            f"its own JARVIS_HOME; only a process that declares "
            f"{RUNTIME_MODE_ENV}={PRODUCTION} may touch {live}."
        )