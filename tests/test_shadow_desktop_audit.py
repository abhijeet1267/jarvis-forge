"""A desktop or device step is *checked*, never previewed, and never run.

Before this tier, a plan that resized a window or sent a file to a phone got
one sentence -- "acts outside this process ... effect is unknown". That is
honest but says nothing a person can use. The middle tier added here reports
what is locally knowable: the target the plan names, the registry's verdict
about the tool and its risk tier, the permission gate's answer (reused, not
reimplemented), any declared verification method, and the one reversibility the
registry itself declares.

The tests below pin two things that must not drift:

* the ladder -- ``predicted`` (computed), ``statically_validated`` (checked,
  not run), ``not_simulated`` (nothing known), ``would_be_refused`` (gate said
  no) -- and that a checked step is never counted as previewed;
* the invariant that made a shadow worth anything: this module executes
  nothing. The AST test is structural, not behavioural: it fails if any call in
  ``shadow.py`` names ``execute``, ``run``, ``apply``, ``write_text``,
  ``write_bytes``, ``unlink`` or ``rmtree``.
"""

from __future__ import annotations

import ast
import inspect

import pytest

from jarvis.core import shadow as shadow_module
from jarvis.core.shadow import ShadowMission


def _allow(tool, params, device, session_id):
    return {"allowed": True, "decision": "EXECUTE", "reason": "allowlisted"}


def _confirm(tool, params, device, session_id):
    return {"allowed": False, "decision": "CONFIRM",
            "reason": "level 3 (destructive) action requires confirmation"}


def _block(tool, params, device, session_id):
    return {"allowed": False, "decision": "BLOCK", "reason": "policy refuses it"}


class _Spec:
    """The fields shadow.py reads from a registry spec, and nothing else."""

    def __init__(self, risk="DESTRUCTIVE", tags=(), reversible=False,
                 requires_confirmation=True, verification_method=""):
        self.risk = risk
        self.tags = tuple(tags)
        self.reversible = reversible
        self.requires_confirmation = requires_confirmation
        self.verification_method = verification_method


class _Registry:
    """A stand-in for ToolRegistry: ``get`` only, exactly what shadow uses."""

    def __init__(self, specs):
        self._specs = dict(specs)

    def get(self, name):
        return self._specs.get(name)


@pytest.fixture()
def workspace(tmp_path):
    return tmp_path


# -- the ladder -------------------------------------------------------------

def test_a_desktop_step_is_checked_not_previewed():
    """Resizing a window is reported as checked; the effect was not observed.

    `predicted` would claim the shadow computed what the resize would do, and
    `would_run` would claim more still. Neither is true: nothing ran.
    """
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_resize_window",
          "params": {"application": "TextEdit", "window": "note-1",
                     "width": 800, "height": 600}}],
        gate=_allow)

    step = report["steps"][0]
    assert step["verdict"] == "statically_validated"
    assert step["verdict"] not in ("predicted", "would_run")
    assert "not observed" in step["detail"]
    assert step["target"] == {"application": "TextEdit", "window": "note-1"}


def test_a_device_step_is_checked_not_previewed():
    """Sending a file to a phone names the device and stays honest."""
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "send_to_device",
          "params": {"path": "/tmp/note.txt", "target_device": "pixel-8"}}],
        gate=_allow)

    step = report["steps"][0]
    assert step["verdict"] == "statically_validated"
    assert step["target"]["target_device"] == "pixel-8"
    assert step["family"] == "device"
    assert "not observed" in step["detail"]


def test_a_file_step_is_still_previewed_not_merely_checked(workspace):
    """The stronger claim survives: a computed effect is `would_run`/`predicted`."""
    target = workspace / "note.txt"
    target.write_text("on disk", encoding="utf-8")

    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "write_file",
          "params": {"path": str(target), "content": "written"}},
         {"step_id": "S2", "tool": "read_file", "params": {"path": str(target)}}],
        gate=_allow)

    assert report["steps"][0]["verdict"] == "would_run"
    assert report["steps"][1]["verdict"] == "predicted"
    for step in report["steps"]:
        assert step["verdict"] != "statically_validated"
    assert target.read_text(encoding="utf-8") == "on disk"


def test_an_unknown_tool_is_still_not_simulated():
    """A tool in neither family gets nothing claimed about it."""
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "open_url",
          "params": {"url": "https://example.com"}}],
        gate=_allow)

    step = report["steps"][0]
    assert step["verdict"] == "not_simulated"
    assert "unknown" in step["detail"]


def test_the_gates_refusal_outranks_a_static_check():
    """A refused desktop step is refused -- the gate's answer is reused, not
    overwritten by the weaker 'checked' verdict."""
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_click", "params": {"x": 10, "y": 20}}],
        gate=_block)

    step = report["steps"][0]
    assert step["verdict"] == "would_be_refused"
    assert "policy refuses it" in step["detail"]


def test_an_approval_required_desktop_step_says_approval_not_checked():
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_click", "params": {"x": 10, "y": 20}}],
        gate=_confirm)

    assert report["steps"][0]["verdict"] == "would_need_approval"


# -- what the check reports -------------------------------------------------

def test_the_registry_facts_and_gate_answer_are_reported():
    registry = _Registry({"desktop_resize_window": _Spec(
        risk="DESTRUCTIVE", tags=("desktop", "windows"),
        reversible=True, requires_confirmation=True)})

    report = ShadowMission(registry=registry).run(
        [{"step_id": "S1", "tool": "desktop_resize_window",
          "params": {"application": "TextEdit", "width": 800, "height": 600}}],
        gate=_allow)

    step = report["steps"][0]
    assert step["registry"] == {"registered": True, "risk": "destructive",
                                "requires_confirmation": True}
    assert step["gate"] == {"allowed": True, "decision": "EXECUTE"}


def test_only_window_geometry_is_marked_reversible():
    """A resize is undone by resizing back; a click and a phone send are not
    claimed reversible, because nothing declares a way back."""
    registry = _Registry({
        "desktop_resize_window": _Spec(tags=("desktop",), reversible=True),
        "desktop_click": _Spec(tags=("desktop",), reversible=False),
        "send_to_device": _Spec(tags=("phone",), reversible=True),
    })
    report = ShadowMission(registry=registry).run(
        [{"step_id": "S1", "tool": "desktop_resize_window",
          "params": {"application": "TextEdit"}},
         {"step_id": "S2", "tool": "desktop_click", "params": {"x": 1, "y": 2}},
         {"step_id": "S3", "tool": "send_to_device",
          "params": {"path": "/tmp/a", "target_device": "pixel-8"}}],
        gate=_allow)

    assert report["steps"][0]["reversibility"] == "REVERSIBLE"
    assert report["steps"][1]["reversibility"] == "UNKNOWN"
    # The registry declares send_to_device reversible, but the brief says only
    # window_geometry ops may be marked -- a file transfer is not geometry.
    assert report["steps"][2]["reversibility"] == "UNKNOWN"


def test_a_declared_verification_method_is_carried_and_absence_is_unknown():
    registry = _Registry({"desktop_resize_window": _Spec(
        tags=("desktop",), verification_method="check_window_geometry")})

    report = ShadowMission(registry=registry).run(
        [{"step_id": "S1", "tool": "desktop_resize_window",
          "params": {"application": "TextEdit"}},
         {"step_id": "S2", "tool": "desktop_click", "params": {"x": 1, "y": 2}}],
        gate=_allow)

    assert report["steps"][0]["verification_method"] == "check_window_geometry"
    assert report["steps"][1]["verification_method"] == "unknown"
    assert "Declared verification: unknown" in report["steps"][1]["detail"]


def test_a_desktop_tool_outside_the_name_list_is_found_by_its_tag():
    """Classification comes from the registry's own tags, so a newly
    registered desktop tool is checked without editing shadow.py."""
    registry = _Registry({"desktop_brand_new": _Spec(tags=("desktop", "windows"))})

    report = ShadowMission(registry=registry).run(
        [{"step_id": "S1", "tool": "desktop_brand_new", "params": {}}],
        gate=_allow)

    assert report["steps"][0]["verdict"] == "statically_validated"


def test_an_unregistered_tool_says_so_and_cannot_run():
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_ghost", "params": {}}],
        gate=_allow)

    step = report["steps"][0]
    assert step["verdict"] == "statically_validated"
    assert step["registry"]["registered"] is False
    assert "not in the tool registry" in step["detail"]


# -- the conclusion's accounting -------------------------------------------

def test_the_conclusion_does_not_count_a_checked_step_as_previewed():
    """`statically_validated` is a weaker claim than a preview and the sentence
    must not add them together."""
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_resize_window",
          "params": {"application": "TextEdit"}}],
        gate=_allow)

    assert report["summary"]["statically_validated"] == 1
    assert report["summary"]["would_run"] == 0
    conclusion = report["conclusion"]
    # The claim is explicitly denied, not merely reworded.
    assert "has a previewed effect" in conclusion
    assert "none was run" in conclusion


def test_a_mixed_plan_names_previews_and_checks_separately(workspace):
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "write_file",
          "params": {"path": str(workspace / "a.txt"), "content": "x"}},
         {"step_id": "S2", "tool": "send_to_device",
          "params": {"path": str(workspace / "a.txt"), "target_device": "pixel-8"}}],
        gate=_allow)

    assert report["summary"]["would_run"] == 1
    assert report["summary"]["statically_validated"] == 1
    conclusion = report["conclusion"]
    assert "1 of 2 step(s) can be previewed" in conclusion
    assert "checked" in conclusion and "not run" in conclusion


def test_a_shadow_constructed_without_a_gate_does_not_claim_it_was_allowed():
    report = ShadowMission().run(
        [{"step_id": "S1", "tool": "desktop_click", "params": {"x": 1, "y": 2}}])

    step = report["steps"][0]
    assert step["verdict"] == "statically_validated"
    assert step["gate"] == {"allowed": False, "decision": "NOT_ASKED"}
    assert "no permission gate was asked" in step["detail"]


# -- the invariant: this module executes nothing ---------------------------

#: Calls that would make the shadow a run. Any attribute call with one of these
#: names anywhere in the module fails the test -- not just in the new code.
_EXECUTING_CALLS = frozenset({
    "execute", "run", "apply", "write_text", "write_bytes", "unlink", "rmtree",
})


def _executing_calls(source: str):
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _EXECUTING_CALLS:
                found.append((node.func.attr, getattr(node, "lineno", 0)))
    return found


def test_shadow_py_contains_no_executing_call():
    """Structural, not behavioural: the source of the module is parsed and any
    call whose attribute is a known effect is a failure. A new helper that
    reaches for one of these would be caught even before it runs in a test."""
    source = inspect.getsource(shadow_module)
    assert _executing_calls(source) == []


def test_the_ast_helper_catches_a_planted_executing_call():
    """The guard above is only worth something if it fails on real input."""
    planted = "def f(x):\n    return x.write_text('hello')\n"
    assert ("write_text", 2) in _executing_calls(planted)
    planted_run = "self.run([1])\n"
    assert ("run", 1) in _executing_calls(planted_run)
