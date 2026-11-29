#!/usr/bin/env python3
"""Report whether a Vantage bundle carries the parked_confirmation contract.

Three things must be true for Mission Control's mission-level Run to settle a
second parked step correctly:

  1. the bundled BACKEND answers it: missions_routes._dump attaches
     `parked_confirmation` to every mission payload;
  2. the bundled SWIFT app decodes it: APIModels.Mission has the field;
  3. the bundled SWIFT app reads it: MissionControlView does not derive the
     confirmation by scanning step details for the word "confirmation".

A candidate that lists 1 and 2 but still scans detail text (3) will pick an
earlier step's spent id and the run will be refused -- so all three are
checked, and the scan is checked last because its absence is the whole point.
"""
from __future__ import annotations

import sys
from pathlib import Path


def report(bundle: Path) -> tuple[bool, list[str]]:
    res = bundle / "Contents" / "Resources"
    binary = bundle / "Contents" / "MacOS" / "Vantage"
    rows: list[str] = []
    ok = True

    routes = res / "jarvis" / "api" / "missions_routes.py"
    if not routes.exists():
        rows.append(f"  backend: MISSING {routes}")
        ok = False
    else:
        src = routes.read_text(encoding="utf-8", errors="replace")
        attaches = 'payload["parked_confirmation"]' in src
        helper = "def _parked_confirmation(" in src
        rows.append(f"  backend attaches parked_confirmation: {attaches}")
        rows.append(f"  backend computes it (_parked_confirmation): {helper}")
        ok = ok and attaches and helper

    if not binary.exists():
        rows.append(f"  swift binary: MISSING {binary}")
        return False, rows

    blob = binary.read_bytes().decode("latin-1", errors="replace")
    decodes = "parked_confirmation" in blob
    reads = "parkedConfirmation" in blob
    # The old client found the id by scanning English. Its absence is the fix.
    scans = 'range(of: "confirmation ' in blob
    rows.append(f"  swift decodes parked_confirmation field: {decodes}")
    rows.append(f"  swift reads it (parkedConfirmation): {reads}")
    rows.append(f"  swift still SCANS step detail for 'confirmation ': {scans}")

    ok = ok and decodes and reads and not scans
    return ok, rows


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: check_parked_confirmation_contract.py <Vantage.app> [...]",
              file=sys.stderr)
        return 2
    worst = 0
    for raw in argv[1:]:
        bundle = Path(raw).expanduser()
        print(bundle)
        ok, rows = report(bundle)
        for row in rows:
            print(row)
        print(f"  VERDICT: {'CONTRACT PRESENT' if ok else 'CONTRACT INCOMPLETE'}")
        print()
        if not ok:
            worst = 1
    return worst


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))