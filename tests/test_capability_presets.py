"""Capability presets: authorization without a second authority path.

The brief separates two questions the engine used to answer with one:

* **Authorization** -- may this device use this capability at all?
* **Confirmation** -- if it may, must this particular action be approved first?

These tests are about the first, and about the ways a preset could quietly
become a hole rather than a control. Three are load-bearing:

1. Applying a preset must never write a standing grant. ``grant`` downgrades a
   CONFIRM-tier reversible tool to EXECUTE, so a preset that granted would hand
   out unattended execution for a whole risk tier at once.
2. Applying a permissive preset must not lift a denial the user made by hand.
   "Widen the preset" is not consent to undo a "no".
3. PHYSICAL stays out of reach of every preset. Locks, vehicles, payments and
   machinery act on the world in ways a backup cannot undo.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient
from jarvis.core.models import PlannedAction, PolicyDecision, RiskLevel

from tests.conftest import AUTH_HEADERS


def _api():
    return importlib.import_module("jarvis.api.app")


@pytest.fixture()
def client():
    with TestClient(_api().app, base_url="http://127.0.0.1:8765",
                    headers=AUTH_HEADERS) as test_client:
        yield test_client


@pytest.fixture()
def core():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore()


def _clear_policy(core) -> None:
    """A device-less denial binds every device, so a leftover row would make a
    later test read "blocked" for a reason it never created."""
    core.db.execute("DELETE FROM permissions")


# -- the presets themselves ---------------------------------------------------

def test_the_four_presets_exist_and_escalate(client):
    r = client.get("/permissions/presets")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert [row["preset"] for row in rows] == ["observer", "assistant", "operator", "custom"]
    denied = {row["preset"]: row["denied_count"] for row in rows}
    assert denied["observer"] >= denied["assistant"] >= denied["operator"] >= 0
    assert denied["custom"] == 0, "custom must not deny anything by itself"


def test_a_preset_is_derived_from_the_registry_not_a_second_list(client, core):
    """The counts must match the registry the engine consults under the same
    rules it uses. If someone hand-writes a tool list here it will drift the
    moment a tool is added."""
    from jarvis.security import presets

    live = core.tools.all()
    described = {row["preset"]: row for row in client.get("/permissions/presets").json()}
    for name in ("observer", "assistant", "operator"):
        expected = len(presets.denied_specs(name, live))
        assert described[name]["denied_count"] == expected, name
        # The count must equal the registry's own answer, not a stored constant.
        assert described[name]["denied_count"] > 0, name


def test_no_real_preset_reaches_physical(client, core):
    """PHYSICAL is in no preset. A device gets it only by removing the denial
    by hand, one capability at a time.

    ``custom`` is excluded on purpose: it is the absence of a preset, not a
    wider one, and denies nothing by definition.
    """
    physical = [s.name for s in core.tools.all() if s.risk is RiskLevel.PHYSICAL]
    if not physical:
        pytest.skip("no PHYSICAL-tier tools registered")
    for row in client.get("/permissions/presets").json():
        if row["preset"] == "custom":
            continue
        denied = set(row["denied_tools"])
        reachable = [name for name in physical
                     if name not in denied and name not in ("emergency_stop",)]
        assert not reachable, f"{row['preset']} leaves PHYSICAL reachable: {reachable}"


def test_no_preset_ever_denies_the_emergency_stop(client, core):
    """The stop is PHYSICAL-tier because it moves machinery, but it is the
    safety door, not an action on the world. ``permission_revoke`` refuses to
    revoke it (409) one device at a time; a preset must not do it to every
    device at once through the back door of a risk ceiling."""
    _clear_policy(core)
    assert core.tools.has("emergency_stop")
    for preset in ("observer", "assistant", "operator"):
        client.post(f"/permissions/presets/{preset}")
        assert not core.policy.is_revoked("emergency_stop"), (
            f"{preset} denied emergency_stop, removing the safety door")
    details = {r["preset"]: r["denied_tools"]
               for r in client.get("/permissions/presets").json()}
    for preset, tools in details.items():
        assert "emergency_stop" not in tools, f"{preset} lists the stop as denied"


# -- applying one -------------------------------------------------------------

def test_applying_observer_denies_everything_above_read(client, core):
    _clear_policy(core)
    r = client.post("/permissions/presets/observer")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preset"] == "observer"
    assert body["denied_count"] > 0
    above_read = [s.name for s in core.tools.all()
                  if int(s.risk) > int(RiskLevel.READ) and s.name != "emergency_stop"]
    for name in above_read:
        assert core.policy.is_revoked(name), f"{name} was not denied by observer"
    assert not core.policy.is_revoked("emergency_stop"), (
        "observer denied the emergency stop, which would remove the safety door")


def test_applying_a_preset_never_writes_a_grant(client, core):
    """The property that keeps the whole thing honest: presets write denials
    only. A single granted row would upgrade CONFIRM to EXECUTE for that tool."""
    _clear_policy(core)
    client.post("/permissions/presets/operator")
    granted = core.db.query("SELECT tool FROM permissions WHERE granted = 1")
    assert not granted, f"a preset wrote standing grants: {[g['tool'] for g in granted]}"
    body = client.post("/permissions/presets/operator").json()
    assert body["granted_anything"] is False


def test_a_denied_tool_is_actually_blocked_by_the_engine(client, core):
    """End to end: after Observer, a write capability is refused by the policy
    engine itself, not merely marked denied in a table."""
    _clear_policy(core)
    client.post("/permissions/presets/observer")
    write_tool = next((s for s in core.tools.all()
                       if int(s.risk) > int(RiskLevel.READ)
                       and "laptop_main" in s.allowed_devices), None)
    if write_tool is None:
        pytest.skip("no above-READ tool on laptop_main to exercise")
    outcome = core.policy.evaluate(PlannedAction(
        step_id=1, tool=write_tool.name, params={}, device="laptop_main"))
    assert outcome.decision is PolicyDecision.BLOCK, (
        f"{write_tool.name} still reached {outcome.decision} under observer")


def test_widening_the_preset_does_not_lift_a_hand_made_denial(client, core):
    """Tighten to observer, then move to operator. The destructive tools the
    user refused stay refused -- a preset is a starting point, not consent to
    undo a decision."""
    _clear_policy(core)
    client.post("/permissions/presets/observer")
    destructive = [s.name for s in core.tools.all()
                   if int(s.risk) > int(RiskLevel.EXTERNAL)]
    if not destructive:
        pytest.skip("nothing above EXTERNAL to test with")
    client.post("/permissions/presets/operator")
    still_denied = [name for name in destructive if core.policy.is_revoked(name)]
    assert still_denied, "moving to a wider preset silently lifted every denial"


def test_a_device_scoped_preset_leaves_other_devices_alone(client, core):
    _clear_policy(core)
    r = client.post("/permissions/presets/observer", json={"device": "laptop_main"})
    assert r.status_code == 200, r.text
    assert r.json()["device"] == "laptop_main"
    rows = core.db.query("SELECT device FROM permissions")
    assert rows and all(row["device"] == "laptop_main" for row in rows), (
        "a device-scoped preset wrote rows that bind everywhere")


def test_an_unknown_preset_is_refused_and_writes_nothing(client, core):
    _clear_policy(core)
    r = client.post("/permissions/presets/total-control")
    assert r.status_code == 400, r.text
    assert core.db.query("SELECT * FROM permissions") == []


def test_applying_a_preset_is_audited(client, core):
    _clear_policy(core)
    client.post("/permissions/presets/observer")
    rows = core.db.query(
        "SELECT * FROM action_logs WHERE intent = 'permission.preset' ORDER BY rowid DESC LIMIT 1")
    assert rows, "applying a preset left no audit record"
    assert rows[0]["result"] == "success"


def test_applying_the_same_preset_twice_says_what_it_did(client, core):
    """Re-applying must be idempotent in effect: the second call rewrites the
    same rows and reports the same effective state."""
    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    first = client.post("/permissions/presets/observer", json={"device": "laptop_main"}).json()
    second = client.post("/permissions/presets/observer", json={"device": "laptop_main"}).json()
    assert first["denied_count"] == second["denied_count"]
    assert second["previous_preset"] == "observer", (
        "the second application did not recognise the preset already in force")
    assert len(second["written"]) == len(first["written"])


# -- the transition bug, pinned ------------------------------------------------

def test_widening_a_preset_actually_widens(client, core):
    """Measured 2026-11-28: Observer then Operator left write_file BLOCKed, so
    the selected preset and the effective permissions disagreed. The preset a
    device is in must describe what it can actually do."""
    from jarvis.security import presets

    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/observer", json={"device": "laptop_main"})
    assert core.policy.is_revoked("write_file", "laptop_main"), (
        "observer should have denied a file write")

    client.post("/permissions/presets/operator", json={"device": "laptop_main"})
    assert not core.policy.is_revoked("write_file", "laptop_main"), (
        "operator still refuses a file write that observer denied -- the preset "
        "in force no longer describes the effective permissions")
    assert presets.current_preset(core.db, "laptop_main") == "operator"


def test_narrowing_a_preset_actually_narrows(client, core):
    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/operator", json={"device": "laptop_main"})
    assert not core.policy.is_revoked("open_application", "laptop_main"), (
        "operator should allow opening applications")
    client.post("/permissions/presets/observer", json={"device": "laptop_main"})
    assert core.policy.is_revoked("open_application", "laptop_main"), (
        "observer must deny opening applications, which operator allowed")
    assert core.policy.is_revoked("read_file", "laptop_main"), (
        "observer must deny file reads: a risk ceiling alone would allow them")


def test_a_manual_denial_survives_a_preset_transition(client, core):
    """The user's own "no" is preserved across both directions: a preset may
    remove only the rows its own previous preset wrote."""
    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/operator", json={"device": "laptop_main"})
    client.post("/permissions/open_application/revoke", json={"device": "laptop_main"})
    assert core.policy.is_revoked("open_application", "laptop_main")

    # Widen, then narrow, then widen again.
    for preset in ("operator", "observer", "operator"):
        client.post(f"/permissions/presets/{preset}", json={"device": "laptop_main"})
        assert core.policy.is_revoked("open_application", "laptop_main"), (
            f"moving to {preset} silently lifted a denial the user made by hand")


def test_the_preset_row_records_the_previous_preset(client, core):
    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/observer", json={"device": "laptop_main"})
    r = client.post("/permissions/presets/operator", json={"device": "laptop_main"}).json()
    assert r["previous_preset"] == "observer"
    assert r["preset"] == "operator"


def test_custom_is_a_recorded_state_not_a_missing_row(client, core):
    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/operator", json={"device": "laptop_main"})
    client.post("/permissions/presets/custom", json={"device": "laptop_main"})
    rows = core.db.query("SELECT preset FROM device_presets WHERE device_id='laptop_main'")
    assert rows and rows[0]["preset"] == "custom", (
        "custom must be recorded so 'no preset' is a fact, not the absence of one")


# -- semantic grouping, not risk ceilings ---------------------------------------

def test_observer_cannot_read_arbitrary_files(client, core):
    """read_file is READ-tier, so a risk ceiling alone would allow it. Reading
    arbitrary files is a broad privacy grant the brief rules out for Observer."""
    from jarvis.security import presets
    spec = core.tools.get("read_file")
    assert not presets.spec_is_allowed("observer", spec), (
        "observer allows read_file because it is only a read -- that is the "
        "exact privacy boundary the preset exists to keep")
    assert presets.spec_is_allowed("assistant", spec), (
        "assistant should be able to read files")


def test_operator_does_not_become_an_administrator(client, core):
    """Operator is a strong operator, not root. Host-configuration tools stay
    out of reach even though they sit inside Operator's risk ceiling."""
    from jarvis.security import presets
    for name in ("run_allowlisted_command", "enable_host_persistence",
                 "mac_security_assessment"):
        spec = core.tools.get(name)
        if spec is None:
            continue
        assert not presets.spec_is_allowed("operator", spec), (
            f"operator allows {name}; operator must not be a synonym for "
            "unrestricted administrator access")


def test_an_unclassified_tool_fails_closed(client, core):
    """A tool whose metadata names nothing recognised must not become remotely
    available under a restrictive preset just because nobody classified it."""
    from jarvis.core.models import RiskLevel as RL
    from jarvis.core.models import ToolSpec
    from jarvis.security import presets

    stranger = ToolSpec(name="brand_new_thing", description="unclassified",
                        agent="mystery", risk=RL.READ, tags=())
    assert presets.group_of(stranger) == presets.UNCLASSIFIED_GROUP
    for preset in ("observer", "assistant", "operator"):
        assert not presets.spec_is_allowed(preset, stranger), (
            f"{preset} allowed an unclassified tool")
    assert presets.spec_is_allowed("custom", stranger), (
        "custom should leave individual decisions to the denial rows")


def test_one_device_preset_does_not_govern_another(client, core):
    """The preset in force is per-device. Applying Observer to one phone must
    not restrict a different one."""
    from jarvis.security import presets

    _clear_policy(core)
    core.db.execute("DELETE FROM device_presets")
    client.post("/permissions/presets/observer", json={"device": "phone_main"})
    assert presets.current_preset(core.db, "phone_main") == "observer"
    assert presets.current_preset(core.db, "eg34") == "custom"
