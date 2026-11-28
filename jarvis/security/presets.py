"""Capability presets: Observer, Assistant, Operator, Custom.

The brief draws a line the existing engine was missing. *Authorization* -- which
capabilities a device may exercise at all -- is a different question from
*confirmation* -- whether a given action of an allowed capability must be
approved before it runs. A device may read the battery without being asked, and
separately be allowed to delete a file only with an approval each time.
Collapsing the two into one dial is how a "fully trusted" device ends up able to
wipe a disk unattended.

What a preset is NOT:

* It is not a grant. Every preset is applied as *denials* through
  ``PolicyStore.revoke``. Writing ``granted=1`` would downgrade CONFIRM-tier
  tools to EXECUTE, handing out authority the user never offered -- the hole
  ``restore`` exists to avoid.
* It never lifts a deliberate block. Moving to a permissive preset removes only
  the denials the previous *preset* wrote, never a person's own denial.
* It cannot make anything more likely to run unattended. The risk classifier and
  the autonomy dial still run, and the dial can only tighten.

## Two things the first version got wrong, both fixed here

1. **A risk ceiling is not a capability classification.** RiskLevel says how much
   damage an action can do, not what kind of action it is. ``read_file`` is READ
   and so is ``get_battery_status``; an Observer that trusted the tier would
   hand a remote device arbitrary file reads, which is exactly the privacy
   boundary the brief forbids. Conversely ``write_clipboard`` is LOW but
   ``create_event`` is EXTERNAL, so a pure ceiling cannot express "let it open
   apps but not mail anyone". The ceiling is kept as a backstop and the real
   decision is made on the semantic group, which is derived from the tool's
   existing ``agent`` and ``tags`` metadata rather than a second list that would
   drift.

2. **Widening a preset left the old denials in force.** Measured 2026-11-28:
   Observer then Operator left ``write_file`` BLOCKed, so the selected preset and
   the effective permissions disagreed and the UI would have shown a preset that
   did not describe reality. Denial rows now record a ``source`` and a transition
   removes only ``source='preset'`` rows from before, preserving the user's own.

## Unknown tools

A tool with no recognised group is treated as ``administrative`` for every
preset except Custom. A newly registered tool therefore does not become remotely
available under a restrictive preset just because nobody classified it yet --
the default fails closed, which is the only direction a permission default may
fail.
"""

from __future__ import annotations

from typing import Dict, FrozenSet, List, Optional, Tuple

from ..core.models import RiskLevel, ToolSpec

# ---------------------------------------------------------------------------
# Semantic capability groups
# ---------------------------------------------------------------------------
#
# Every group names something a person would recognise as one kind of power, so
# the UI can explain a restriction in those terms instead of listing tool names.

#: group -> (human label, what it lets a device do)
GROUP_LABELS: Dict[str, str] = {
    "status": "Host and device status",
    "observation": "Missions and activity",
    "chat": "Chat and questions",
    "memory": "Memory and knowledge",
    "files_read": "Reading files",
    "files_write": "Changing files",
    "apps": "Opening applications",
    "desktop": "Desktop interaction",
    "screen": "Screen observation",
    "browser": "Browser interaction",
    "coding": "Coding operations",
    "system": "System configuration",
    "comms": "External communication",
    "calendar": "Calendar and tasks",
    "research": "Research and the web",
    "automation": "Automation and schedules",
    "media": "Home and media control",
    "physical": "Physical operations",
    "devices": "Managing other devices",
    "design": "Documents and designs",
    "administrative": "Administrative operations",
}

#: What each preset may use. A group absent from the set is denied.
#:
#: Read the rows as increasing ceilings, with two deliberate gaps that a plain
#: risk ordering would have closed:
#:
#: * Observer gets status, mission observation and chat, but NOT ``files_read``.
#:   Reading arbitrary files is a broad privacy grant; "it is only a read" is
#:   the argument this brief rules out.
#: * Operator gets files, apps, desktop, browser and physical-ish device
#:   management, but NOT ``system`` (changing the host's configuration) and NOT
#:   ``administrative``. Operator is a strong operator, not an administrator.
PRESET_GROUPS: Dict[str, FrozenSet[str]] = {
    "observer": frozenset({
        "status", "observation", "chat",
    }),
    "assistant": frozenset({
        "status", "observation", "chat", "memory", "files_read",
        "research", "calendar", "design",
    }),
    "operator": frozenset({
        "status", "observation", "chat", "memory", "files_read", "files_write",
        "research", "calendar", "design", "apps", "desktop", "screen",
        "browser", "coding", "automation", "media", "devices", "comms",
    }),
    # Custom has no group list: every capability is decided by individual rows.
    "custom": None,
}

PRESET_ORDER = ("observer", "assistant", "operator", "custom")

PRESET_SUMMARIES = {
    "observer": "Watch only. Host and device health, mission progress and chat — "
                "nothing that changes the Mac or reads its files.",
    "assistant": "Adds memory, file reading, research, calendar and documents. "
                 "Still nothing that changes the Mac or drives its desktop.",
    "operator": "Adds applications, desktop and browser control, file changes, "
                "coding and messaging. Host configuration and administrative "
                "operations stay out of reach.",
    "custom": "No preset in force. The individual denials below are the whole answer.",
}

#: Tools a preset must never deny, whatever group or tier they sit in.
#:
#: ``emergency_stop`` is PHYSICAL because it moves real machinery -- but it is
#: the stop, not an action *on* the world. A preset that denied it would remove
#: the safety door from every device at once, which is the one thing the
#: permission surface already refuses to do one device at a time
#: (``permission_revoke`` returns 409 for this tool).
PRESET_EXEMPT = frozenset({"emergency_stop"})

#: Group assigned to a tool whose metadata names nothing recognised.
#:
#: Fail closed: an unclassified tool is administrative, so no named preset other
#: than Custom makes it available remotely.
UNCLASSIFIED_GROUP = "administrative"

# Agent name -> group, where the agent's remit is unambiguous.
_AGENT_GROUP: Dict[str, str] = {
    "laptop": "system",      # refined per-tool below
    "calendar": "calendar",
    "coding": "coding",
    "design": "design",
    "email": "comms",
    "home": "media",
    "automation": "automation",
    "planner": "calendar",
    "research": "research",
    "scheduler": "automation",
    "vision": "screen",
    "watch": "devices",
    "phone": "devices",
    "robotics": "physical",
    "car": "status",
}

# Tag -> group, checked before the agent default because a tag is the more
# specific statement. Ordered: the first match wins.
_TAG_GROUP: Tuple[Tuple[str, str], ...] = (
    ("mission", "observation"),
    ("task", "observation"),
    ("audit", "observation"),
    ("memory", "memory"),
    ("knowledge", "memory"),
    ("file", "files_read"),
    ("files", "files_read"),
    ("folder", "files_read"),
    ("storage", "files_read"),
    ("archive", "files_write"),
    ("write", "files_write"),
    ("organize", "files_write"),
    ("destructive", "files_write"),
    ("app", "apps"),
    ("open", "apps"),
    ("desktop", "desktop"),
    ("pointer", "desktop"),
    ("keyboard", "desktop"),
    ("accessibility", "desktop"),
    ("ui", "desktop"),
    ("window", "desktop"),
    ("windows", "desktop"),
    ("screen", "screen"),
    ("vision", "screen"),
    ("ocr", "screen"),
    ("browser", "browser"),
    ("web", "browser"),
    ("git", "coding"),
    ("workspace", "coding"),
    ("terminal", "system"),
    ("security", "system"),
    ("system", "system"),
    ("persistence", "system"),
    ("notification", "comms"),
    ("email", "comms"),
    ("transfer", "comms"),
    ("phone", "devices"),
    ("pairing", "devices"),
    ("watch", "devices"),
    ("motion", "physical"),
    ("experiment", "physical"),
    ("robotics", "physical"),
    ("safety", "physical"),
    ("calendar", "calendar"),
    ("meeting", "calendar"),
    ("google", "calendar"),
    ("recipe", "research"),
    ("research", "research"),
    ("sources", "research"),
    ("citations", "research"),
    ("automation", "automation"),
    ("routine", "automation"),
    ("home", "media"),
    ("media", "media"),
    ("artifact", "design"),
    ("diagram", "design"),
    ("docs", "design"),
    ("document", "design"),
    ("location", "status"),
    ("battery", "status"),
    ("status", "status"),
    ("health", "status"),
)

# Specific laptop-agent tools that the agent default would misgroup.
_TOOL_GROUP: Dict[str, str] = {
    "read_file": "files_read",
    "search_files": "files_read",
    "list_directory": "files_read",
    "check_path_exists": "files_read",
    "review_downloads": "files_read",
    "read_clipboard": "files_read",
    "write_file": "files_write",
    "copy_file": "files_write",
    "move_file": "files_write",
    "delete_file": "files_write",
    "trash": "files_write",
    "restore_from_trash": "files_write",
    "compress_path": "files_write",
    "write_clipboard": "files_write",
    "open_application": "apps",
    "close_app": "apps",
    "focus_application": "apps",
    "find_and_open": "apps",
    "open_document": "apps",
    "open_project_folder": "files_read",
    "open_user_folder": "files_read",
    "open_url": "browser",
    "get_battery_status": "status",
    "system_status": "status",
    "get_time": "status",
    "get_vantage_status": "status",
    "get_running_applications": "status",
    "get_frontmost_application": "status",
    "get_location_summary": "status",
    "mac_security_assessment": "system",
    "check_storage": "status",
    "get_host_persistence_status": "system",
    "enable_host_persistence": "system",
    "disable_host_persistence": "system",
    "run_allowlisted_command": "system",
    "take_screenshot": "screen",
    "get_mission_status": "observation",
    "get_recent_activity": "observation",
    "get_pending_confirmations": "observation",
    "get_current_task": "observation",
    "check_agent_status": "observation",
    "ask_question": "chat",
    "explain_last_failure": "chat",
    "preview_operation": "observation",
    "stop_current_task": "observation",
    "cancel_mission": "observation",
    "desktop_observe": "screen",
    "desktop_inspect_ui": "screen",
    "get_desktop_control_state": "desktop",
    "desktop_control_probe": "desktop",
    "desktop_identity": "desktop",
    "desktop_permissions": "desktop",
    "desktop_windows": "desktop",
    "desktop_verify_change": "desktop",
}


def group_of(spec: ToolSpec) -> str:
    """The semantic group a tool belongs to.

    Checked in order: the tool's own explicit mapping, then its tags, then its
    agent, then the fail-closed default. Derived from metadata that already
    exists on every ToolSpec, so registering a tool does not require touching
    this file to have it classified sensibly.
    """
    explicit = _TOOL_GROUP.get(spec.name)
    if explicit:
        return explicit
    for tag in spec.tags:
        mapped = dict(_TAG_GROUP).get(tag)
        if mapped:
            return mapped
    agent = _AGENT_GROUP.get(spec.agent)
    if agent and agent != "system":
        return agent
    # The laptop agent spans files, apps, desktop, system and observations, so
    # its default is the narrow-and-safe one only when nothing else matched.
    return agent or UNCLASSIFIED_GROUP


def normalise(name: str) -> str:
    """Return the canonical preset name, or raise for one we do not have."""
    key = (name or "").strip().lower()
    if key not in PRESET_GROUPS:
        raise ValueError(
            f"unknown preset {name!r}; expected one of {', '.join(PRESET_ORDER)}")
    return key


def spec_is_allowed(preset: str, spec: ToolSpec) -> bool:
    """Whether this preset leaves ``spec`` reachable at all.

    Both gates apply: the semantic group must be in the preset's set, and the
    tool must not sit above the preset's risk ceiling. The second is a backstop
    for a tool whose group looks harmless but whose tier is not -- a PHYSICAL
    action miscategorised as ``status`` would still be refused.
    """
    if spec.name in PRESET_EXEMPT:
        return True
    groups = PRESET_GROUPS[normalise(preset)]
    if groups is None:
        return True
    if group_of(spec) not in groups:
        return False
    return int(spec.risk) <= int(PRESET_CEILINGS[normalise(preset)])


#: The maximum risk tier each named preset allows, as a backstop to the group
#: sets above. PHYSICAL is in no preset: a device reaches it only by removing
#: the denial by hand, one capability at a time.
PRESET_CEILINGS: Dict[str, RiskLevel] = {
    "observer": RiskLevel.READ,
    "assistant": RiskLevel.EXTERNAL,
    "operator": RiskLevel.DESTRUCTIVE,
    "custom": RiskLevel.PHYSICAL,
}


def denied_specs(preset: str, specs: List[ToolSpec]) -> List[ToolSpec]:
    """The specs this preset denies, in registry order."""
    return [s for s in specs if not spec_is_allowed(preset, s)]


def describe(preset: str, specs: List[ToolSpec]) -> Dict[str, object]:
    """What this preset would do, without doing it."""
    key = normalise(preset)
    denied = denied_specs(key, specs)
    groups = PRESET_GROUPS[key]
    allowed_groups = sorted(groups) if groups is not None else sorted(
        {group_of(s) for s in specs})
    denied_groups: Dict[str, int] = {}
    for spec in denied:
        label = group_of(spec)
        denied_groups[label] = denied_groups.get(label, 0) + 1
    return {
        "preset": key,
        "summary": PRESET_SUMMARIES[key],
        "groups": allowed_groups,
        "group_labels": {g: GROUP_LABELS.get(g, g) for g in allowed_groups},
        "tool_count": len(specs),
        "denied_count": len(denied),
        "denied_by_group": denied_groups,
        "denied_tools": sorted(s.name for s in denied),
    }


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def current_preset(db, device_id: Optional[str]) -> str:
    """The preset in force for a device, or 'custom' when none was applied."""
    if not device_id:
        return "custom"
    rows = db.query("SELECT preset FROM device_presets WHERE device_id = ?", (device_id,))
    return rows[0]["preset"] if rows else "custom"


def apply(policy, db, preset: str, specs: List[ToolSpec],
          device: Optional[str] = None, actor: str = "user") -> Dict[str, object]:
    """Move a device to a preset, touching only the denials a preset owns.

    The transition is the part that has to be right:

    * Denials written by the *previous* preset are removed, because they
      describe a policy that is no longer in force. Without this, Observer then
      Operator leaves ``write_file`` blocked and the selected preset lies.
    * Denials written by a *person* (``source='user'``) are preserved, because a
      preset is a starting point and not consent to undo a "no".
    * New denials are written with ``source='preset'`` so the next transition
      can tell them apart.

    A device-wide preset (``device=None``) governs the rows that name no device.
    Scoping is explicit in the caller: applying to one device must not silently
    restrict every other device, and applying globally must be asked for.
    """
    from .presets import PRESET_EXEMPT  # local: keeps the module import graph flat

    key = normalise(preset)
    denied = denied_specs(key, specs)
    previous = current_preset(db, device)

    # 1. Remove only the previous preset's own denials, for this scope.
    if device is None:
        db.execute("DELETE FROM permissions WHERE source = 'preset' AND device IS NULL")
    else:
        db.execute("DELETE FROM permissions WHERE source = 'preset' AND device = ?",
                   (device,))

    # 2. Write the new preset's denials, skipping anything a person already denied
    #    (the row stays, and the reason stays the person's).
    written: List[str] = []
    preserved: List[str] = []
    for spec in denied:
        if spec.name in PRESET_EXEMPT:
            continue
        if policy.is_revoked(spec.name, device):
            preserved.append(spec.name)
            continue
        policy.revoke(spec.name, device=device, source="preset")
        written.append(spec.name)

    # 3. Record the preset as the device's current state. A transition to
    #    'custom' still records it, so "no preset" is itself a recorded fact
    #    rather than the absence of a row.
    db.execute(
        """
        INSERT INTO device_presets (device_id, preset, applied_by, applied_at)
        VALUES (?, ?, ?, datetime('now'))
        ON CONFLICT(device_id) DO UPDATE SET
            preset = excluded.preset,
            applied_by = excluded.applied_by,
            applied_at = datetime('now')
        """,
        (device or "", key, actor),
    )

    return {
        "preset": key,
        "previous_preset": previous,
        "device": device,
        "denied_count": len(denied),
        "written": sorted(written),
        "preserved_manual_denials": sorted(preserved),
        # Stated so a caller cannot mistake a preset for a grant path.
        "granted_anything": False,
    }
