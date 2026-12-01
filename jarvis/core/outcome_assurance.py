"""Outcome Assurance: observe what actually happened, past the filesystem.

The mission runner already verifies a job by re-reading the world after the
steps ran -- but every observer it had was a *file* observer (a file contains a
needle, hashes to a value, is absent, matches another file). An effect anywhere
else -- a page answered, a command exited cleanly, an application is in front,
a port is listening -- could only be recorded UNKNOWN. UNKNOWN is honest, but it
is also the whole answer whenever the thing being verified is not a file.

This module adds observers for those. The rule every one keeps is the same rule
the file observers keep, and it is why these are trustworthy at all:

* **An observer reads the world, never the executor's own message.** It does not
  accept *which tool ran* or *what the tool said*; it is handed the thing to
  look at (a URL, an argv, a process name) and reports only what it now sees.
* **It never guesses.** A timeout, a permissions error, a missing binary is
  UNKNOWN with the reason, not a failure dressed as a success -- and never
  VERIFIED from a non-answer. "The check could not run" and "the check ran and
  the world is wrong" are different sentences and stay different.
* **It is declarative.** A mission row names a kind and its fields as JSON. The
  runner resolves that to one of these observers by name; a condition cannot
  smuggle in a callable. This is the same surface ``_verifier_from_spec``
  already reads, extended -- not a second verification path.

What this is not: a general "run any command and trust it" verifier. The command
observer runs an **allowlisted, argv-only** command with a timeout and matches
its stdout. Anything else is refused with a reason, because an observer that
will run whatever a condition asks is an execution path wearing a check's name.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from ..core.missions import ConditionStatus
from ..logging_setup import get_logger

log = get_logger("core.outcome_assurance")

#: The kinds this module can observe. ``_verifier_from_spec`` in the runner
#: resolves a condition's ``kind`` against this set; a kind not here yields the
#: existing UNKNOWN rather than a silent pass.
KINDS: Tuple[str, ...] = (
    "url_body",          # http(s): the body contains (or does not contain) text
    "url_status",        # http(s): the status code is one of a set
    "command_output",    # an allowlisted argv exits 0 and its stdout contains text
    "process_running",   # a process name is present in the process table
    "port_listening",    # a local TCP port accepts a connection
    "app_frontmost",     # macOS: the frontmost application is (or is not) a name
    "desktop_element",   # macOS: an AX element is present, and optionally enabled
    # macOS: an AX element's own value equals (or contains) an expected string.
    # Distinct from `desktop_element`, which only answers "is it there". A note
    # mission's whole point is the text, so presence cannot verify it: measured
    # 2026-11-29, a mission that opened TextEdit, created a document and wrote
    # the text reported `executed-but-unverifiable` because no condition could
    # read the value back.
    "desktop_text",
)

#: The only argv a ``command_output`` observer will run. An observer that runs
#: whatever a condition names would be an execution path, not an observation, so
#: this is an allowlist rather than a denylist. Each entry is a whole argv
#: prefix; extra arguments are allowed only after it.
ALLOWED_COMMANDS: Dict[str, Tuple[str, ...]] = {
    "echo": ("/bin/echo",),
    "test_file": ("/bin/test", "-e"),
    "uname": ("/usr/bin/uname",),
    "git_status": ("/usr/bin/git", "status", "--porcelain"),
    "ls": ("/bin/ls",),
}

#: A single observation is a look, not a job. Two seconds is long enough for a
#: local page or command and short enough that a mission's final verification
#: cannot hang on a wedged one.
DEFAULT_TIMEOUT_S = 2.0

#: What a verification observation reports back, independent of the enum name.
@dataclass
class Observation:
    status: str        # verified | failed | unknown
    detail: str        # what the observer actually saw, in a sentence

    def to_verification(self, condition_id: str):
        # `Verification` and `ConditionStatus` live in the runner/missions
        # modules, which import this one inside `_verifier_from_spec`; importing
        # them at module load would be a cycle. Resolved at call time instead.
        from .mission_runner import Verification as MissionVerification

        status = {
            "verified": ConditionStatus.VERIFIED,
            "failed": ConditionStatus.FAILED,
        }.get(self.status, ConditionStatus.UNKNOWN)
        return MissionVerification(condition_id, status, self.detail)


_VERIFIED, _FAILED, _UNKNOWN = "verified", "failed", "unknown"


def _blocked_by_egress(url: str) -> Optional[Observation]:
    """Refuse a URL the egress firewall does not admit, as UNKNOWN.

    An observation of an address this Mac may not contact is not a failed check;
    it is a check that could not be made. Reporting FAILED would blame the
    mission for the firewall's decision, and reporting VERIFIED would invent a
    reading. UNKNOWN with the reason is the only honest state.
    """
    try:
        from ..security.egress import EgressRefused, require

        require(url)
        return None
    except EgressRefused as exc:
        return Observation(_UNKNOWN, f"the egress firewall refused the check: {exc}")
    except Exception as exc:  # pragma: no cover - defensive
        return Observation(_UNKNOWN, f"the egress firewall could not decide: {exc}")


# -- the observers -----------------------------------------------------------

def observe_url(url: str, *, needle: str = "", absent: bool = False,
                timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """Read a URL's body and report whether it contains ``needle``.

    ``absent=True`` asks the opposite question (the page no longer contains it),
    which is how "the old banner is gone" is verified without trusting the deploy
    tool that removed it.
    """
    import urllib.request

    from ..net import DeadlineExceeded, EgressRefused, http_read

    refusal = _blocked_by_egress(url)
    if refusal is not None:
        return refusal
    try:
        raw = http_read(urllib.request.Request(url, headers={"User-Agent": "Vantage/1.0"}),
                        total=timeout, what=url)
    except DeadlineExceeded as exc:
        return Observation(_UNKNOWN, f"the page did not answer in {exc.seconds:g}s")
    except EgressRefused as exc:  # raced a privacy-mode flip
        return Observation(_UNKNOWN, f"the egress firewall refused the check: {exc}")
    except Exception as exc:
        return Observation(_UNKNOWN, f"the page could not be read: {exc}")

    text = raw.decode("utf-8", "replace")
    present = needle in text
    if absent:
        if present:
            return Observation(_FAILED, f"{url} still contains {needle!r}")
        return Observation(_VERIFIED, f"{url} answers and no longer contains {needle!r}")
    if present:
        return Observation(_VERIFIED, f"{url} contains {needle!r} ({len(raw)} bytes)")
    return Observation(_FAILED, f"{url} answered but does not contain {needle!r}")


def observe_url_status(url: str, *, codes: Sequence[int] = (), timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """Read a URL and report whether its HTTP status is one of ``codes``.

    A connection that is refused, or an address the firewall blocks, is UNKNOWN
    rather than a failed status -- there was no status to compare.
    """
    import urllib.error
    import urllib.request

    from ..net import DeadlineExceeded, EgressRefused, http_read

    refusal = _blocked_by_egress(url)
    if refusal is not None:
        return refusal
    wanted = [int(c) for c in (codes or ())]
    try:
        http_read(urllib.request.Request(url, headers={"User-Agent": "Vantage/1.0"}),
                  total=timeout, what=url)
        status = 200
    except urllib.error.HTTPError as exc:
        status = int(getattr(exc, "code", 0) or 0)
    except DeadlineExceeded as exc:
        return Observation(_UNKNOWN, f"the page did not answer in {exc.seconds:g}s")
    except EgressRefused as exc:
        return Observation(_UNKNOWN, f"the egress firewall refused the check: {exc}")
    except Exception as exc:
        return Observation(_UNKNOWN, f"the page could not be reached: {exc}")

    if not wanted:
        return Observation(_UNKNOWN, "the condition names no status codes to match")
    if status in wanted:
        return Observation(_VERIFIED, f"{url} answered {status}")
    return Observation(_FAILED, f"{url} answered {status}, expected one of {wanted}")


def observe_command(key: str, *, needle: str = "", args: Sequence[str] = (),
                    timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """Run one allowlisted argv and report whether its stdout contains ``needle``.

    A non-zero exit is FAILED with the stderr text; a binary that is missing or a
    command that times out is UNKNOWN. The command must be a named entry in
    :data:`ALLOWED_COMMANDS` -- an unknown name is refused, not guessed at.
    """
    def _run() -> Observation:
        import subprocess

        prefix = ALLOWED_COMMANDS.get(str(key or "").strip())
        if prefix is None:
            return Observation(
                _UNKNOWN,
                f"{key!r} is not an allowlisted command; an observer will not run "
                f"arbitrary programs (known: {sorted(ALLOWED_COMMANDS)})")
        argv = list(prefix) + [str(a) for a in (args or ())]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            return Observation(_UNKNOWN, f"{argv[0]} is not installed")
        except subprocess.TimeoutExpired:
            return Observation(_UNKNOWN, f"{' '.join(argv)} did not finish in {timeout:g}s")
        except OSError as exc:
            return Observation(_UNKNOWN, f"{' '.join(argv)} could not be started: {exc}")

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[:200]
            return Observation(_FAILED, f"{' '.join(argv)} exited {proc.returncode}"
                                        + (f": {detail}" if detail else ""))
        out = proc.stdout or ""
        if needle and needle not in out:
            return Observation(_FAILED, f"{' '.join(argv)} ran but its output does not "
                                        f"contain {needle!r}")
        return Observation(_VERIFIED, f"{' '.join(argv)} exited 0"
                                      + (f" and printed {needle!r}" if needle else ""))

    return _run()


def _basename(path: str) -> str:
    """The last path component of ``path``, without a trailing slash."""
    return (path or "").strip().rstrip("/").rsplit("/", 1)[-1]


def _names_match(candidate_path: str, needle: str, *, exact: bool = True) -> bool:
    """Whether one row of ``ps -axo comm=`` names the process ``needle``.

    ``ps`` emits the full executable path, so a substring test over the whole
    row answers "yes" for ``Calculator`` whenever ``CalculatorHelper`` is the
    only thing running. That is a false positive, and it is the difference
    between a mission claiming VERIFIED about the process it asked for and
    claiming it about a different one. The precise test compares the executable
    basename for equality, case-insensitively (the macOS filesystem is). A
    ``needle`` that is itself a path is reduced to its basename the same way, so
    naming the absolute path still matches. ``exact=False`` reinstates the old
    substring test for a caller that genuinely wants it.
    """
    candidate = (candidate_path or "").strip()
    want = (needle or "").strip()
    if not candidate or not want:
        return False
    if not exact:
        return want.lower() in candidate.lower()
    return _basename(candidate).lower() == _basename(want).lower()


def observe_process(name: str, *, absent: bool = False, timeout: float = DEFAULT_TIMEOUT_S,
                    grace: float = 0.0, exact: bool = True) -> Observation:
    """Report whether a process named ``name`` is in the process table.

    ``ps`` is used rather than a library so this reads the same table a person
    would. A read that fails is UNKNOWN, never "not running" -- an unread table
    is not evidence of absence.

    Matching is exact by default: the executable's basename must equal ``name``
    (case-insensitively), so ``Calculator`` does not match ``CalculatorHelper``.
    ``exact=False`` restores the historical substring test for a caller that
    really means "any process whose path contains this".

    ``grace`` is a bounded wait used only for the *absent* case. A quit is
    asynchronous: an application asked to close may still be exiting when the
    check runs, so a single immediate look reports "still running" about a
    process that is already on its way out. Measured: `close Calculator` quit the
    app, and verification one moment later said "calculator is still running",
    failing a condition that had in fact been satisfied. Waiting up to ``grace``
    seconds for the process to disappear is still an observation -- it reads the
    table again rather than assuming -- and it cannot turn absence into a false
    pass, because the wait only ever ends on the process actually being gone.
    """
    def _run() -> Observation:
        import subprocess
        import time as _time

        deadline = _time.monotonic() + max(0.0, float(grace))
        while True:
            try:
                proc = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True,
                                      text=True, timeout=timeout)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return Observation(_UNKNOWN, f"the process table could not be read: {exc}")
            if proc.returncode != 0:
                return Observation(_UNKNOWN, "the process table could not be read")
            table = proc.stdout or ""
            needle = (name or "").strip()
            if not needle:
                return Observation(_UNKNOWN, "the condition names no process")
            present = any(_names_match(line, needle, exact=exact)
                          for line in table.splitlines())
            if absent:
                if not present:
                    return Observation(_VERIFIED, f"{needle} is no longer running")
                if _time.monotonic() >= deadline:
                    return Observation(_FAILED, f"{needle} is still running")
                _time.sleep(0.25)
                continue
            if present:
                return Observation(_VERIFIED, f"{needle} is running")
            return Observation(_FAILED, f"{needle} is not in the process table")

    return _run()


def observe_port(port: int, *, host: str = "127.0.0.1",
                 timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """Report whether a local TCP port accepts a connection right now."""
    import socket

    try:
        port_int = int(port)
    except (TypeError, ValueError):
        return Observation(_UNKNOWN, "the condition names no port")
    if not (0 < port_int < 65536):
        return Observation(_UNKNOWN, f"{port_int} is not a usable port")
    try:
        with socket.create_connection((host, port_int), timeout=timeout):
            return Observation(_VERIFIED, f"{host}:{port_int} accepts a connection")
    except OSError as exc:
        return Observation(_FAILED, f"{host}:{port_int} refused a connection: {exc}")


def observe_app_frontmost(name: str, *, absent: bool = False,
                          timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """macOS: report whether ``name`` is the application in front.

    This is an *observation*, not a control: it asks System Events and refuses to
    guess when Accessibility permission is missing. Missing permission is
    UNKNOWN, never a failed match.
    """
    if not (name or "").strip():
        return Observation(_UNKNOWN, "the condition names no application")
    script = 'tell application "System Events" to name of first application process whose frontmost is true'

    def _run() -> Observation:
        import subprocess

        try:
            proc = subprocess.run(["/usr/bin/osascript", "-e", script],
                                  capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Observation(_UNKNOWN, f"the frontmost application could not be read: {exc}")
        detail = (proc.stderr or proc.stdout or "").strip()
        if proc.returncode != 0:
            if "-1712" in detail:
                return Observation(_UNKNOWN, "System Events did not answer in time "
                                             "(an Accessibility prompt may be waiting)")
            if "-1743" in detail or "not authorized" in detail.lower():
                return Observation(_UNKNOWN, "reading the frontmost application needs "
                                             "Accessibility permission")
            return Observation(_UNKNOWN, f"the frontmost application could not be read: {detail[:160]}")
        front = (proc.stdout or "").strip().splitlines()[0] if proc.stdout.strip() else ""
        if not front:
            return Observation(_UNKNOWN, "System Events named no frontmost application")
        match = front.lower() == name.strip().lower()
        if absent:
            if match:
                return Observation(_FAILED, f"{name} is still in front")
            return Observation(_VERIFIED, f"{front} is in front, not {name}")
        if match:
            return Observation(_VERIFIED, f"{name} is the application in front")
        return Observation(_FAILED, f"{front} is in front, not {name}")

    return _run()


# -- resolving a declarative condition ---------------------------------------

def observer_for_spec(spec: str) -> Optional[Callable[[], Observation]]:
    """Turn a condition's JSON spec into a zero-argument observation, or None.

    None means "this build cannot observe that", which the runner records as
    UNKNOWN -- the same contract ``_verifier_from_spec`` already has for the file
    observers. A spec naming an unknown ``kind`` returns None rather than a
    verifier that would pass everything.
    """
    if not spec:
        return None
    try:
        parsed = json.loads(spec)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    kind = str(parsed.get("kind") or "")

    if kind == "url_body":
        url = str(parsed.get("url") or "")
        if not url:
            return None
        return lambda: observe_url(url, needle=str(parsed.get("needle") or ""),
                                   absent=bool(parsed.get("absent")),
                                   timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "url_status":
        url = str(parsed.get("url") or "")
        if not url:
            return None
        return lambda: observe_url_status(
            url, codes=[int(c) for c in (parsed.get("codes") or ())],
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "command_output":
        key = str(parsed.get("command") or "")
        if not key:
            return None
        return lambda: observe_command(
            key, needle=str(parsed.get("needle") or ""),
            args=[str(a) for a in (parsed.get("args") or ())],
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "process_running":
        name = str(parsed.get("process") or "")
        if not name:
            return None
        return lambda: observe_process(
            name, absent=bool(parsed.get("absent")),
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S),
            grace=float(parsed.get("grace") or 0.0),
            exact=bool(parsed.get("exact", True)))
    if kind == "port_listening":
        try:
            port = int(parsed.get("port"))
        except (TypeError, ValueError):
            return None
        return lambda: observe_port(
            port, host=str(parsed.get("host") or "127.0.0.1"),
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "app_frontmost":
        name = str(parsed.get("app") or "")
        if not name:
            return None
        return lambda: observe_app_frontmost(
            name, absent=bool(parsed.get("absent")),
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "desktop_element":
        app = str(parsed.get("application") or "")
        keyword = str(parsed.get("keyword") or "")
        if not keyword:
            return None
        # A desktop step's own act-then-verify: the element it pressed is read
        # back afterwards. `role` narrows an otherwise ambiguous name; `absent`
        # inverts it for a step whose point is that the element went away.
        return lambda: observe_desktop_element(
            app, keyword, role=str(parsed.get("role") or ""),
            absent=bool(parsed.get("absent")),
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    if kind == "desktop_text":
        app = str(parsed.get("application") or "")
        keyword = str(parsed.get("keyword") or "")
        expected = str(parsed.get("expected") or "")
        role = str(parsed.get("role") or "")
        # Named by keyword OR role: a document's text area has no name of its
        # own, so requiring a keyword made every note mission unobservable.
        if not app or not (keyword or role) or not expected:
            return None
        return lambda window_id=0: observe_desktop_text(
            app, keyword, expected, role=role, window_id=window_id,
            timeout=float(parsed.get("timeout") or DEFAULT_TIMEOUT_S))
    return None


def _window_ids(application: str) -> list:
    """Every open window id for an application, newest first is not guaranteed."""
    try:
        from ..desktop import executor

        found = executor.windows(application)
    except Exception:  # noqa: BLE001 - a broken observer is a failed check
        return []
    rows = found.get("windows") if isinstance(found, dict) else None
    return [int(r.get("window_id") or 0) for r in (rows or []) if int(r.get("window_id") or 0)]


def observe_desktop_text(application: str, keyword: str, expected: str, *,
                         role: str = "", window_id: int = 0,
                         timeout: float = DEFAULT_TIMEOUT_S) -> "Observation":
    """Read an Accessibility element's own value and compare it with ``expected``.

    This is the observer a write mission needs. `observe_desktop_element` can say
    *the element is there*, which is true of an empty document too -- so a note
    mission driven by it would report a verification it never made. This reads
    the value back and compares it with what the person asked for.

    **Which document.** With a ``window_id`` the read is rooted at that window
    and nowhere else; a window that is gone answers UNKNOWN rather than falling
    back to another document. Without one, every open window of the application
    is searched and the mission verifies only when **exactly one** holds the
    expected text. Zero leaves it unverified, and more than one is ambiguous and
    also unverified -- a check that cannot tell two documents apart must not
    claim the one it was asked about.

    Reading the frontmost document instead was the earlier behaviour, and it
    would confirm a note the mission never wrote whenever another window
    happened to contain the same words.

    The comparison is on the **observed** prefix: the executor caps a reported
    value at 300 characters, so a longer payload is compared against the same
    number of characters rather than failing on a truncation this side did not
    cause.
    """
    try:
        from ..desktop import executor
    except Exception as exc:  # noqa: BLE001
        return Observation("unknown", f"observer error: {type(exc).__name__}: {exc}")

    def read(window: int) -> str:
        try:
            found = executor.read_element(application, keyword, role=role,
                                          window_id=window)
        except Exception:  # noqa: BLE001
            return ""
        element = found.get("element") if isinstance(found, dict) else None
        return str((element or {}).get("value") or "")

    # The executor reports at most the first VALUE_CAP characters of a value, so
    # a note longer than that can only be confirmed on its prefix. Below the cap
    # the comparison is exact -- and a *shorter* observation than the expected
    # text is a mismatch, not a prefix match, which is what makes "different
    # text" fail.
    VALUE_CAP = 300
    want = expected
    truncated = len(expected) > VALUE_CAP

    if window_id:
        actual = read(window_id)
        if not actual:
            return Observation(
                "unknown",
                f"the intended document (window {window_id}) is no longer readable "
                f"in {application}")
        if (actual == want) or (truncated and actual == want[:VALUE_CAP]):
            return Observation(
                "verified",
                f"window {window_id} of {application} -- the document this mission "
                "created -- holds exactly the requested text")
        return Observation(
            "failed",
            f"window {window_id} of {application} holds {actual[:80]!r}, not the "
            "requested text")

    # No recorded window: verify against content, and only when it is unique.
    matches, seen = [], 0
    for wid in _window_ids(application):
        seen += 1
        actual = read(wid)
        if actual and (actual == want or (truncated and actual == want[:VALUE_CAP])):
            matches.append(wid)
    if len(matches) == 1:
        return Observation(
            "verified",
            f"exactly one {application} window holds the requested text")
    if len(matches) > 1:
        return Observation(
            "unknown",
            f"{len(matches)} {application} windows hold that text, so the intended "
            "one cannot be identified")
    return Observation(
        "failed",
        f"none of the {seen} {application} window(s) holds the requested text")


def observe_desktop_element(application: str, keyword: str, *, role: str = "",
                            absent: bool = False,
                            timeout: float = DEFAULT_TIMEOUT_S) -> Observation:
    """Observe whether an Accessibility element is present (and enabled).

    This is the honest half of a desktop action: the action reports only that
    the OS accepted it, and this reads back whether the element the person
    aimed at is really there afterwards. It never opens, presses or types --
    it reads -- so it is safe to run after any step.

    Absence is reported as a value rather than an error so a "the dialog went
    away" condition can be satisfied without treating a missing element as a
    failure of the check itself.
    """
    try:
        from ..desktop import executor  # imported lazily: the observer must not
        # require a desktop on import, only when a desktop condition runs.
        found = executor.read_element(application, keyword, role=role)
    except Exception as exc:  # noqa: BLE001 - a broken observer is a failed check
        return Observation(_UNKNOWN, f"observer error: {type(exc).__name__}: {exc}")
    element = found.get("element") if isinstance(found, dict) else None
    present = bool(element)
    # Absence is a real observation about the world, not a failure of the check:
    # a "the dialog went away" condition is satisfied by it.
    if absent:
        return (Observation(_VERIFIED, f"{keyword!r} is absent")
                if not present
                else Observation(_FAILED, f"{keyword!r} is still present"))
    if not present:
        return Observation(_FAILED, f"{keyword!r} not found in {application}")
    enabled = bool(element.get("enabled", True)) if isinstance(element, dict) else True
    return Observation(
        _VERIFIED,
        f"{keyword!r} is present in {application}"
        + ("" if enabled else " but disabled"))

def verifier_from_spec(spec: str, condition_id: str):
    """A ``Verifier`` for the mission runner, backed by an assurance observer.

    The result is UNKNOWN without an observation when this build cannot read the
    world the spec names -- never a pass.
    """
    observation = observer_for_spec(spec)

    def verify(mission) -> Any:  # noqa: ANN001 - the runner's Mission type
        if observation is None:
            return Observation(
                _UNKNOWN,
                "this build has no observer for that condition",
            ).to_verification(condition_id)
        try:
            # A step that created a window records it in its detail; the
            # observer is pointed at that document rather than at whichever one
            # happens to be in front. Read here, at verification time, because
            # the id does not exist until the step has run.
            #
            # A *target* window counts too, and it is the only one some
            # missions record: `cmd+n` makes a new window only when the
            # application has none, and with a document already open it writes
            # into the one in front instead, which the shortcut step records as
            # `[target_window:N]`. Binding on `created_window` alone left those
            # missions unbound, and the unbound observer searches *every*
            # document -- so a decoy holding the same text could answer for the
            # intended one. Measured 2026-11-29: identical missions bound and
            # verified through window 6339 when the tag was `created_window`,
            # and the same window's write was reported "none of the 10 TextEdit
            # window(s) holds the requested text" when the tag was
            # `target_window` -- the write was really there, read back through
            # the element; only the verification had lost its binding.
            bound = _created_window(mission) or _target_window(mission)
            if bound:
                try:
                    obs = observation(window_id=bound)
                except TypeError:
                    # An observer that does not take a window can only describe
                    # the application, so a window-bound mission falls back to
                    # its own unbound check rather than failing outright.
                    obs = observation()
            else:
                obs = observation()
            return obs.to_verification(condition_id)
        except Exception as exc:  # an observer must never crash a verification pass
            return Observation(_UNKNOWN, f"the observer raised: {exc}").to_verification(
                condition_id)

    return verify


def _created_window(mission) -> int:
    """The window id a mission's steps recorded creating, or 0.

    Only a step whose tool reported one carries it, and only the newest is
    used: a mission that makes two documents is verified against the second,
    which is the one a later "the note you made" refers to.
    """
    return _last_tagged_window(mission, "created_window")


def _target_window(mission) -> int:
    """The window id the mission's *next* step is aimed at, or 0.

    ``created_window`` says what a step made; this reads the window a later step
    was pointed at (``[target_window:N]``). The distinction matters when a write
    follows a create: the write must go into the document the mission made, and
    with several text areas open a role-only lookup has no way to tell them
    apart -- measured, it answered ``target_ambiguous`` and wrote nothing.
    """
    return _last_tagged_window(mission, "target_window")


def _last_tagged_window(mission, tag: str) -> int:
    import re as _re

    found = 0
    pattern = _re.compile(r"\[" + tag + r":(\d+)\]")
    for step in getattr(mission, "steps", None) or []:
        detail = str(getattr(step, "detail", "") or "")
        m = pattern.search(detail)
        if m:
            found = int(m.group(1))
    return found


def supported_kinds() -> List[Dict[str, Any]]:
    """What this build can observe, for a screen that lists it."""
    return [
        {"kind": "url_body", "question": "does this page's body contain (or lack) this text?",
         "carries": "a GET to the URL"},
        {"kind": "url_status", "question": "is the HTTP status one of these codes?",
         "carries": "a GET to the URL"},
        {"kind": "command_output", "question": "does this allowlisted command exit 0 and say this?",
         "carries": f"one of {sorted(ALLOWED_COMMANDS)}"},
        {"kind": "process_running", "question": "is this process in the table (or gone)?",
         "carries": "a `ps` read"},
        {"kind": "port_listening", "question": "does this local port accept a connection?",
         "carries": "a loopback connect"},
        {"kind": "app_frontmost", "question": "is this application in front (or not)?",
         "carries": "one System Events query, permission-gated"},
        {"kind": "desktop_element",
         "question": "is this UI element present in the application (or gone)?",
         "carries": "one Accessibility read through the desktop executor"},
        {"kind": "desktop_text",
         "question": "does this element hold exactly this text?",
         "carries": "one Accessibility read through the desktop executor"},
    ]