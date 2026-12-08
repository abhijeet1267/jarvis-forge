#!/usr/bin/env python3
"""Stage the native Vantage bundle from a clean checkout.

`macos/Vantage/Vantage.app` had no build script. It was assembled by hand, so
the Swift binary and the Python copy drifted from the source independently and
disagreed with each other under the same version number — measured 2026-11-24:
the bundle claimed 0.2.0 while its own `/health/identity` reported 0.1.0.

This script is the one way to produce that bundle:

    python3 scripts/build_native_bundle.py [--check]

It builds the Swift release binary, stages the current Python source next to
it, stamps the checkout revision and the pipeline's version into both halves,
and ad-hoc signs. `--check` verifies an existing bundle instead of writing one,
so CI (or a person) can ask "does this bundle match the checkout?" without
rebuilding it.

Nothing here touches `dist/Vantage.app`: that is the launcher-based production
bundle, built by `build_app.py`, and it is deliberately not this script's job.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

APPLE_BUNDLE_VERSION_RE = re.compile(r"^\d+(?:\.\d+){0,2}$")


def validate_bundle_version(value: str) -> str:
    """Enforce Apple's CFBundleVersion format: 1 to 3 period-separated integers."""
    cleaned = str(value or "").strip()
    if not APPLE_BUNDLE_VERSION_RE.match(cleaned):
        raise ValueError(
            f"Invalid Apple CFBundleVersion {value!r}: must be 1 to 3 "
            "period-separated non-negative integers (never a Git SHA or letters)."
        )
    return cleaned

PROJECT_DIR = Path(__file__).resolve().parents[1]
BUNDLE = PROJECT_DIR / "macos" / "Vantage" / "Vantage.app"
RESOURCES = BUNDLE / "Contents" / "Resources"
PLIST = BUNDLE / "Contents" / "Info.plist"
BINARY = BUNDLE / "Contents" / "MacOS" / "Vantage"

#: What the bundled backend needs at runtime. Mirrors build_app.py's STAGED_ITEMS
#: minus the launcher-only files (the native app execs `run.py` directly).
STAGED_ITEMS = ("jarvis", "dashboard", "scripts", "run.py", "requirements.txt",
                "pyproject.toml")
STAGED_SKIP = {"__pycache__", ".pytest_cache", ".ruff_cache", "node_modules",
               ".venv", "venv", "tests", "dist", "build", ".git"}

#: The single source of truth for the product version. Both the bundle plist and
#: the backend's reported app_version come from here, which is what stops them
#: disagreeing again.
VERSION_FILE = PROJECT_DIR / "macos" / "Vantage" / "VERSION"


def run(argv: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, **kw)


def version() -> str:
    if VERSION_FILE.exists():
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    return "0.3.0"


def build_number() -> str:
    manifest = PROJECT_DIR / "RELEASE_MANIFEST.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return validate_bundle_version(str(data.get("build", "")))
    return validate_bundle_version("3")


def revision() -> str:
    out = run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_DIR)
    return out.stdout.strip() if out.returncode == 0 else "unknown"


def full_revision() -> str:
    out = run(["git", "rev-parse", "HEAD"], cwd=PROJECT_DIR)
    return out.stdout.strip() if out.returncode == 0 else "unknown"


def build_swift() -> Path:
    """Compile the release binary. Returns its path, or raises."""
    import shlex

    extra = shlex.split(os.environ.get("SWIFT_BUILD_FLAGS", ""))
    proc = run(["swift", "build", "-c", "release", *extra, "--package-path",
                str(PROJECT_DIR / "macos" / "Vantage")])
    if proc.returncode != 0:
        raise SystemExit(f"swift build failed:\n{proc.stdout}\n{proc.stderr}")
    built = PROJECT_DIR / "macos" / "Vantage" / ".build" / "arm64-apple-macosx" \
        / "release" / "Vantage"
    if not built.exists():
        raise SystemExit(f"swift build reported success but {built} is missing")
    return built


def stage_python() -> None:
    """Copy current Python source over the bundled copy, removing stale modules.

    Removing first is the point: a module deleted or renamed upstream must not
    linger in the bundle and be imported at runtime.
    """
    for item in STAGED_ITEMS:
        source = PROJECT_DIR / item
        if not source.exists():
            continue
        target = RESOURCES / item
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        if source.is_dir():
            shutil.copytree(
                source, target,
                ignore=lambda _d, names: {n for n in names
                                          if n in STAGED_SKIP
                                          or n.endswith((".pyc", ".pyo"))})
        else:
            shutil.copy2(source, target)


def write_plist(ver: str, build_num: str) -> None:
    import plistlib

    numeric_build = validate_bundle_version(build_num)
    data = plistlib.loads(PLIST.read_bytes()) if PLIST.exists() else {}
    data.setdefault("CFBundleIdentifier", "com.jarvisforge.vantage")
    data.setdefault("CFBundleName", "Vantage")
    data.setdefault("CFBundleDisplayName", "Vantage")
    data.setdefault("CFBundleExecutable", "Vantage")
    data.setdefault("CFBundlePackageType", "APPL")
    data.setdefault("LSMinimumSystemVersion", "13.0")
    data["CFBundleShortVersionString"] = ver
    data["CFBundleVersion"] = numeric_build
    PLIST.write_bytes(plistlib.dumps(data))


def working_tree_state() -> tuple[str, str]:
    """Fingerprint what the build actually compiled, not just the commit.

    A bundle stamped with a revision alone cannot be reproduced when the tree is
    dirty: the last one compiled Swift changes that were never committed, and
    nothing in the bundle said so. Returning both the cleanliness and a hash of
    the uncommitted diff makes an irreproducible build visible instead of
    silently claiming the commit's contents.
    """
    # Tracked modifications only, matching macos/Vantage/assemble_app.sh.
    #
    # Plain `git status --porcelain` also lists untracked files, so one stray
    # document in the repo root stamped every candidate "dirty" forever — with a
    # fingerprint of the *empty* diff (e3b0c44298fc1c14), a stamp that
    # contradicts itself. Measured 2026-12-05: this tree had no tracked changes
    # and two untracked artifacts, and `--check` still called the bundle stale.
    #
    # An untracked file cannot change what this script packages: it copies
    # STAGED_ITEMS (jarvis, dashboard, scripts, run.py, requirements.txt,
    # pyproject.toml) from the checkout. A modification to any of those, or to
    # any other tracked file, still reports dirty.
    status = run(["git", "status", "--porcelain", "--untracked-files=no"],
                 cwd=PROJECT_DIR).stdout.strip()
    if not status:
        return "clean", ""
    import hashlib

    diff = run(["git", "diff", "HEAD"], cwd=PROJECT_DIR).stdout
    digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16]
    return "dirty", digest


def write_provenance(ver: str, rev: str, build_num: str) -> None:
    """Record sealed BUILD_PROVENANCE.{txt,json} inside the bundle before signing."""
    numeric_build = validate_bundle_version(build_num)
    state, fingerprint = working_tree_state()
    full_sha = full_revision()
    lockfile = PROJECT_DIR / "uv.lock"
    lock_sha = (
        hashlib.sha256(lockfile.read_bytes()).hexdigest()
        if lockfile.is_file()
        else "missing"
    )
    ts_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        f"version={ver}",
        f"build={numeric_build}",
        f"revision={rev}",
        f"git_commit={full_sha}",
        f"working_tree={state}",
        "bundle_id=com.jarvisforge.vantage",
        f"build_timestamp_utc={ts_utc}",
        f"uv_lock_sha256={lock_sha}",
    ]
    if fingerprint:
        lines.append(f"uncommitted_diff_sha256_16={fingerprint}")
    (RESOURCES / "BUILD_PROVENANCE.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "schema": "vantage-build-provenance/1",
        "version": ver,
        "build": numeric_build,
        "revision": rev,
        "git_commit": full_sha,
        "working_tree": state,
        "bundle_id": "com.jarvisforge.vantage",
        "signing_identity": "ad-hoc",
        "release_channel": "local-rc",
        "build_timestamp_utc": ts_utc,
        "build_configuration": "release",
        "build_environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "lockfile_sha256": lock_sha,
    }
    if fingerprint:
        payload["uncommitted_diff_sha256_16"] = fingerprint
    (RESOURCES / "BUILD_PROVENANCE.json").write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )


def write_version_module(ver: str, rev: str) -> None:
    """Make the backend report the same version the bundle declares.

    `app_version` came from a separate constant, which is how the plist and the
    API came to disagree. One file, written at stage time, removes the second
    opinion.
    """
    target = RESOURCES / "jarvis" / "_build_info.py"
    target.write_text(
        '"""Written by scripts/build_native_bundle.py. Do not edit by hand."""\n'
        f'VERSION = "{ver}"\nREVISION = "{rev}"\n',
        encoding="utf-8")


def sign() -> None:
    proc = run(["codesign", "--force", "--deep", "--sign", "-", str(BUNDLE)])
    if proc.returncode != 0:
        raise SystemExit(f"codesign failed: {proc.stderr.strip()}")
    verify = run(["codesign", "--verify", "--strict", str(BUNDLE)])
    if verify.returncode != 0:
        raise SystemExit(f"codesign --verify failed: {verify.stderr.strip()}")


def check() -> int:
    """Report whether an existing bundle matches the checkout."""
    problems: list[str] = []
    import plistlib

    if not BUNDLE.exists():
        print(f"no bundle at {BUNDLE}")
        return 1
    data = plistlib.loads(PLIST.read_bytes()) if PLIST.exists() else {}
    declared = data.get("CFBundleShortVersionString", "")
    if declared != version():
        problems.append(f"plist version {declared!r} != VERSION {version()!r}")
    declared_build = str(data.get("CFBundleVersion", ""))
    expected_build = build_number()
    if not APPLE_BUNDLE_VERSION_RE.match(declared_build) or declared_build != expected_build:
        problems.append(
            f"plist CFBundleVersion {declared_build!r} is not Apple-compliant or != build {expected_build!r}"
        )
    if not (RESOURCES / "BUILD_PROVENANCE.json").is_file():
        problems.append("missing BUILD_PROVENANCE.json in bundle Resources")

    for item in STAGED_ITEMS:
        src = PROJECT_DIR / item
        dst = RESOURCES / item
        if not src.exists():
            continue
        if not dst.exists():
            problems.append(f"missing from bundle: {item}")
            continue
        if src.is_dir():
            proc = run(["diff", "-rq", "--exclude=__pycache__",
                        "--exclude=.pytest_cache", "--exclude=.ruff_cache",
                        str(src), str(dst)])
            if proc.returncode != 0:
                # `_build_info.py` is written by this script, so it exists only in
                # the bundle; anything else that differs is real drift.
                changed = [ln for ln in proc.stdout.splitlines()
                           if ln.strip() and "_build_info.py" not in ln]
                if changed:
                    problems.append(f"{item}/ differs: {len(changed)} path(s)")
        else:
            if run(["diff", "-q", str(src), str(dst)]).returncode != 0:
                problems.append(f"{item} differs")

    if BINARY.exists():
        embedded = run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_DIR).stdout.strip()
        prov = RESOURCES / "BUILD_PROVENANCE.txt"
        if prov.exists():
            text = prov.read_text(encoding="utf-8")
            if f"revision={embedded}" not in text:
                problems.append(f"bundle built from {text.strip().replace(chr(10), ' ')} "
                                f"but checkout is at {embedded}")
    else:
        problems.append("no Swift binary in the bundle")

    # A bundle without its packages cannot start; a `--check` that reports OK on
    # one would be certifying something that does not run. The interpreter named
    # by `python_path.txt` is checked too, since a bundle can be moved or the
    # recorded path can rot.
    packages = RESOURCES / "site-packages"
    if not packages.is_dir() or not any(packages.iterdir()):
        problems.append("no site-packages: the bundled backend cannot import its "
                        "dependencies")
    else:
        missing = [name for name in ("uvicorn", "fastapi", "pydantic")
                   if not (packages / name).exists()
                   and not (packages / f"{name}.py").exists()]
        if missing:
            problems.append(f"site-packages is missing runtime module(s): "
                            f"{', '.join(missing)}")
    recorded = RESOURCES / "python_path.txt"
    if recorded.exists():
        path = recorded.read_text(encoding="utf-8").strip()
        resolved = Path(path) if path.startswith("/") else RESOURCES / path
        if not path or not os.access(resolved, os.X_OK):
            problems.append(f"python_path.txt names no executable interpreter: {path!r}")
    else:
        problems.append("no python_path.txt: the app has no interpreter to start")

    if problems:
        print(f"STALE — {len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"OK — {BUNDLE} matches the checkout at {revision()} (version {version()})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true",
                        help="verify an existing bundle without rebuilding")
    args = parser.parse_args()
    if args.check:
        return check()

    if not BUNDLE.exists():
        raise SystemExit(f"no bundle at {BUNDLE}; the app shell must exist first")

    ver, rev, bnum = version(), revision(), build_number()
    print(f"· building Swift release ({rev})")
    built = build_swift()
    print(f"· staging Swift binary into {BINARY.relative_to(PROJECT_DIR)}")
    shutil.copy2(built, BINARY)
    print("· staging Python source")
    stage_python()
    print(f"· stamping version {ver} (build {bnum}, rev {rev}) into plist and backend")
    write_plist(ver, bnum)
    write_provenance(ver, rev, bnum)
    write_version_module(ver, rev)
    print("· ad-hoc signing")
    sign()
    print(f"done: {BUNDLE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
