"""Stage 6 verification: Connected Ecosystem — Android companion voice/approval
parity over :8766, Home Assistant / Matter REST bridge with PHYSICAL security
actuator gates, and ROS 2 rosbridge JSON transport behind PHYSICAL gates.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

from jarvis.companion import gateway as cmp_gw
from jarvis.core.models import PlannedAction, PolicyDecision, RiskLevel
from jarvis.core.orchestrator import JarvisCore
from jarvis.home.gateway import HomeAssistantTransport, HomeGateway, ZoneDevice
from jarvis.robotics.gateway import Robot, RobotGateway, Ros2BridgeTransport


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class _FakeHttpClient:
    def __init__(self, post_resp: _FakeResponse, get_resp: _FakeResponse | None = None):
        self.posts = []
        self.gets = []
        self._post_resp = post_resp
        self._get_resp = get_resp or _FakeResponse(200, {})

    def post(self, url, *, json=None, headers=None):
        self.posts.append({"url": url, "json": json, "headers": headers})
        return self._post_resp

    def get(self, url, *, headers=None):
        self.gets.append({"url": url, "headers": headers})
        return self._get_resp


def test_companion_gateway_voice_approval_parity_and_pause_denial():
    api_mod = importlib.import_module("jarvis.api.app")
    # Strict subset invariant holds
    assert cmp_gw.PHONE_ALLOWED <= api_mod.PHONE_ALLOWED
    # Voice + approval parity routes are allowed on :8766
    assert cmp_gw._phone_allowed("/voice/status") is True
    assert cmp_gw._phone_allowed("/voice/transcribe") is True
    assert cmp_gw._phone_allowed("/confirmations") is True
    assert cmp_gw._phone_allowed("/confirm/CONF-123") is True
    # Mission pause is denied on both gateway and backend
    assert cmp_gw._phone_allowed("/missions/MIS-1/pause") is False
    assert api_mod._path_allowed("phone", "/missions/MIS-1/pause") is False


def test_home_assistant_transport_service_call_and_state_verification():
    fake = _FakeHttpClient(
        post_resp=_FakeResponse(200, [{"entity_id": "light.study_desk_lamp"}]),
        get_resp=_FakeResponse(200, {"state": "on"}),
    )
    ha = HomeAssistantTransport("http://ha.local:8123", "secret-token", client=fake)
    gw = HomeGateway(
        devices=[ZoneDevice("study.desk_lamp", "study", "light", "Study desk lamp")],
        transport=ha,
    )
    assert gw.online is True
    assert gw.mode == "home_assistant"

    outcome = gw.control(gw.devices[0], on=True, level=0.75)
    assert outcome.delivered is True
    assert outcome.verified is True
    assert fake.posts[0]["url"] == "http://ha.local:8123/api/services/light/turn_on"
    assert fake.posts[0]["json"]["brightness_pct"] == 75
    assert fake.posts[0]["headers"]["Authorization"] == "Bearer secret-token"
    assert fake.gets[0]["url"] == "http://ha.local:8123/api/states/light.study_desk_lamp"


def test_physical_gate_escalates_home_security_actuators_and_robots():
    core = JarvisCore()

    # Ordinary light is LOW (requires confirmation by default, not escalated to level 4 physical)
    light_res = core.policy.evaluate(
        PlannedAction(
            tool="control_home_device",
            params={"device": "study desk lamp", "action": "on"},
            device="laptop_main",
        )
    )
    assert light_res.decision is PolicyDecision.CONFIRM
    assert "physical" not in light_res.reason.lower()

    # Security-sensitive home actuators (alarm/camera/emergency routine) escalate to PHYSICAL CONFIRM
    emergency_res = core.policy.evaluate(
        PlannedAction(
            tool="run_home_routine",
            params={"routine": "emergency"},
            device="laptop_main",
        )
    )
    assert emergency_res.decision is PolicyDecision.CONFIRM
    assert "physical" in emergency_res.reason.lower()

    # Robotics motion is RiskLevel.PHYSICAL -> CONFIRM
    robot_spec = core.tools.get("command_robot_motion")
    assert robot_spec is not None and robot_spec.risk is RiskLevel.PHYSICAL
    robot_res = core.policy.evaluate(
        PlannedAction(
            tool="command_robot_motion",
            params={"robot": "amr_main", "action": "home"},
            device="laptop_main",
        )
    )
    assert robot_res.decision is PolicyDecision.CONFIRM


def test_ros2_bridge_transport_shapes_twist_and_joint_trajectory_envelopes():
    fake = _FakeHttpClient(post_resp=_FakeResponse(200, {"ack": True}))
    ros2 = Ros2BridgeTransport("http://ros2.local:9090/publish", token="ros-secret", client=fake)
    gw = RobotGateway(
        robots=[
            Robot(
                robot_id="amr_main",
                kind="amr",
                name="AMR main",
                pose={"x": 0.0, "y": 0.0, "theta": 0.0},
            ),
            Robot(
                robot_id="arm_01",
                kind="arm",
                name="Robot arm 01",
                joint_angles=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            ),
        ],
        transport=ros2,
    )
    assert gw.online is True
    assert gw.mode == "ros2"

    amr_out = gw.motion(gw.robots[0], "move", pose={"x": 1.0, "y": 0.0, "theta": 0.5}, speed=0.4)
    assert amr_out.delivered is True
    assert amr_out.verified is True
    assert fake.posts[0]["json"]["type"] == "geometry_msgs/msg/Twist"
    assert fake.posts[0]["json"]["msg"]["linear"]["x"] == 0.4

    arm_out = gw.motion(gw.robots[1], "move_joints", joints=[10.0, -20.0, 5.0, 0.0, 0.0, 0.0])
    assert arm_out.delivered is True
    assert arm_out.verified is True
    assert fake.posts[1]["json"]["type"] == "trajectory_msgs/msg/JointTrajectory"
    assert fake.posts[1]["headers"]["Authorization"] == "Bearer ros-secret"
