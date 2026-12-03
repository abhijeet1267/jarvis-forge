"""Execute the palette screen-match logic without XCTest.

    .venv/bin/python scripts/execute_palette_tests.py

This machine has only the CommandLineTools SDK, which carries no XCTest — so
`swift test` cannot build the VantageTests target here (environmental, not a
code defect). The palette assertions in `UniversalSearchScreenTests.swift` test
pure logic, though, and pure logic can still be executed: this extracts the real
`NavItem` (ContentView.swift), `ScreenHit` and `matchScreens`
(UniversalSearch.swift) verbatim by line range, compiles them into a small
binary, and runs the same four assertions the XCTest file states.

If the line numbers drift the extraction is REFUSED (the expected marker is not
found), never silently truncated -- a check against the wrong code would be a
false PASS.
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "macos/Vantage/Sources/Views/ContentView.swift"
SEARCH = ROOT / "macos/Vantage/Sources/Services/UniversalSearch.swift"


def extract() -> str:
    content = CONTENT.read_text(encoding="utf-8").splitlines()
    search = SEARCH.read_text(encoding="utf-8").splitlines()

    def lines(src, first, last, marker):
        block = "\n".join(src[first - 1:last])
        if marker not in block:
            raise SystemExit(f"REFUSED: {marker!r} not found at {first}..{last} "
                             "-- the source moved; update the range")
        return block

    nav = lines(content, 733, 895, "var title: String")
    hit = lines(search, 23, 27, "struct ScreenHit")
    match = lines(search, 250, 271, "static func matchScreens")
    if "case .dataStudio: return \"Data Studio\"" not in nav:
        raise SystemExit("REFUSED: NavItem title map does not look like itself")

    return "\n\n".join([
        "import Foundation",
        nav,
        hit,
        "struct Palette {\n" + match + "\n}",
        ASSERTIONS,
    ])


ASSERTIONS = r"""
var failures = 0
func check(_ cond: Bool, _ what: String) {
    if cond { print("PASS:", what) } else { print("FAIL:", what); failures += 1 }
}
let empty = Palette.matchScreens("")
check(empty.count >= 9, "an empty palette offers the main places (got \(empty.count))")
let items = Set(empty.map(\.item))
check(items.contains(.home) && items.contains(.missions) && items.contains(.settings),
      "empty palette includes home, missions, settings")
check(Palette.matchScreens("dev").contains { $0.item == .developerTeam },
      "\"dev\" finds Developer Team")
check(Palette.matchScreens("data studio").contains { $0.item == .dataStudio },
      "\"data studio\" finds Data Studio")
check(Palette.matchScreens("zzzz-no-such-screen").isEmpty,
      "a query that matches nothing returns no screens")
print(failures == 0 ? "ALL PASS" : "\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
"""


def main() -> int:
    source = extract()
    with tempfile.TemporaryDirectory(prefix="palette-") as work:
        src = Path(work) / "palette_check.swift"
        binary = Path(work) / "palette_check"
        src.write_text(source, encoding="utf-8")
        build = subprocess.run(["/usr/bin/swiftc", "-O", str(src), "-o", str(binary)],
                               capture_output=True, text=True)
        if build.returncode != 0:
            print("compilation failed:\n" + (build.stderr or build.stdout)[-2000:])
            return 1
        run = subprocess.run([str(binary)], capture_output=True, text=True)
        print(run.stdout, end="")
        if run.returncode != 0:
            print(run.stderr, end="")
        return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())