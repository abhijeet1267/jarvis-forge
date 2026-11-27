"""Capability presets: Observer, Assistant, Operator, Custom.

The brief draws a line that the existing engine was missing. *Authorization* --
which capabilities a device may exercise at all -- is a different question from
*confirmation* -- whether a given action of an allowed capability must be
approved before it runs. A device may be allowed to read the battery without
ever being asked, and separately be allowed to delete a file only with an
approval each time. Collapsing the two into one dial is how a "fully trusted"
device ends up able to wipe a disk unattended.

So a preset answers only the first question. It is expressed as a risk ceiling
derived from the tool registry's own `RiskLevel`, never as a hand-written tool
list: a list drifts the moment a new tool is registered, and drifts silently --
the new capability would simply be allowed, which is the wrong direction for a
permission control to fail in.

What a preset is NOT:

* It is not a grant. Every preset is applied as *denials* through
  ``PolicyStore.revoke``, the same door the Revoke button uses. That matters
  because ``restore`` deletes denial rows rather than writing ``granted=1`` --
  a grant would downgrade CONFIRM-tier tools to EXECUTE, handing out authority
  the user never offered. A preset that wrote grants would reopen exactly that
  hole for a whole tier at once.
* It never lifts a deliberate block. Applying a permissive preset does not
  remove an existing denial for a destructive tool: the user said no, and a
  preset is a starting point, not a mandate. Moving to `custom` is the way to
  change a decision by hand.
* It cannot make anything *more* likely to run unattended. The risk classifier
  and the autonomy dial both still run, and the dial can only tighten.

Observer < Assistant < Operator describe increasing ceilings over the registry's
five tiers. `custom` means "no preset is in force" -- the rows on the table,
whatever they are, are the truth.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..core.models import RiskLevel, ToolSpec

#: The ceiling each named preset allows, as a maximum `RiskLevel`.
#:
#: ``Observer``  -- read only. Nothing that changes state anywhere.
#: ``Assistant`` -- adds LOW and EXTERNAL: open an app, start music, write a
#:                  calendar entry, transfer a file. Anything the user would
#:                  expect a helper to do on request.
#: ``Operator``  -- adds DESTRUCTIVE. Deletion, sending mail, uninstalling.
#:                  Still NOT physical: locks, vehicles, payments and machinery
#:                  remain out of reach, because those act on the world in ways
#:                  that cannot be undone by restoring a backup.
#:
#: PHYSICAL is deliberately in no preset. A device reaches it only by removing
#: the denial by hand, one capability at a time.
PRESET_CEILINGS: Dict[str, Optional[RiskLevel]] = {
    "observer": RiskLevel.READ,
    "assistant": RiskLevel.EXTERNAL,
    "operator": RiskLevel.DESTRUCTIVE,
    "custom": None,
}

PRESET_ORDER = ("observer", "assistant", "operator", "custom")

#: Tools a preset must never deny, whatever tier they sit in.
#:
#: ``emergency_stop`` is PHYSICAL-tier because it moves real machinery -- but it
#: is the stop, not an action *on* the world. A preset that denied it would
#: remove the safety door from every device at once, which is the one thing the
#: permission surface already refuses to do one device at a time
#: (``permission_revoke`` returns 409 for exactly this tool). A ceiling rule is
#: blind to that distinction, so it is stated here rather than inferred.
PRESET_EXEMPT = frozenset({"emergency_stop"})

PRESET_SUMMARIES = {
    "observer": "Read only. Nothing that changes state.",
    "assistant": "Read, plus low-risk and external changes such as opening apps, "
                 "writing calendar entries and transferring files.",
    "operator": "Adds destructive actions like deleting files and sending mail. "
                "Physical actions remain out of reach.",
    "custom": "No preset in force. The individual denials below are the whole answer.",
}


def normalise(name: str) -> str:
    """Return the canonical preset name, or raise for one we do not have."""
    key = (name or "").strip().lower()
    if key not in PRESET_CEILINGS:
        raise ValueError(
            f"unknown preset {name!r}; expected one of {', '.join(PRESET_ORDER)}")
    return key


def spec_is_allowed(preset: str, spec: ToolSpec) -> bool:
    """Whether this preset leaves ``spec`` reachable at all.

    ``custom`` allows everything to be decided by the denial rows alone, so it
    reports True here and the table is what speaks. Exempt tools are never
    denied by any preset -- see ``PRESET_EXEMPT``.
    """
    if spec.name in PRESET_EXEMPT:
        return True
    ceiling = PRESET_CEILINGS[normalise(preset)]
    if ceiling is None:
        return True
    return int(spec.risk) <= int(ceiling)


def denied_specs(preset: str, specs: List[ToolSpec]) -> List[ToolSpec]:
    """The specs this preset denies, in registry order."""
    return [s for s in specs if not spec_is_allowed(preset, s)]


def describe(preset: str, specs: List[ToolSpec]) -> Dict[str, object]:
    """What this preset would do, without doing it.

    The counts come from the registry the engine will consult, so a caller can
    show them before asking for confirmation.
    """
    key = normalise(preset)
    denied = denied_specs(key, specs)
    by_risk: Dict[str, int] = {}
    for spec in denied:
        label = spec.risk.name.lower()
        by_risk[label] = by_risk.get(label, 0) + 1
    return {
        "preset": key,
        "summary": PRESET_SUMMARIES[key],
        "ceiling": None if PRESET_CEILINGS[key] is None
                   else PRESET_CEILINGS[key].name.lower(),
        "tool_count": len(specs),
        "denied_count": len(denied),
        "denied_by_risk": by_risk,
        "denied_tools": sorted(s.name for s in denied),
    }


def apply(policy, preset: str, specs: List[ToolSpec],
          device: Optional[str] = None) -> Dict[str, object]:
    """Apply a preset by writing denials through the policy store.

    ``device`` narrows the preset to one device. With no device the denials bind
    everywhere, which is the same asymmetric rule `PolicyStore` already uses for
    a device-less denial.

    Deliberate blocks are preserved: a tool that is already denied stays denied,
    and re-applying a narrower preset is how a user tightens things. Widening
    does NOT remove earlier denials, because removal is `restore`'s job and it
    is one capability at a time -- a preset cannot quietly undo a "no".
    """
    key = normalise(preset)
    denied = denied_specs(key, specs)
    written: List[str] = []
    already: List[str] = []
    for spec in denied:
        if policy.is_revoked(spec.name, device):
            already.append(spec.name)
            continue
        policy.revoke(spec.name, device=device)
        written.append(spec.name)
    return {
        "preset": key,
        "device": device,
        "denied_count": len(denied),
        "written": sorted(written),
        "already_denied": sorted(already),
        # Stated so a caller cannot mistake a preset for a grant path.
        "granted_anything": False,
    }
