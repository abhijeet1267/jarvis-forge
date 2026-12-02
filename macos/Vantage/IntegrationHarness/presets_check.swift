import Foundation

// Headless check that the capability-preset picker's own data path works
// against a live backend: the same calls DevicePermissionsCard makes
// (capabilityPresets -> applyPreset -> effectivePermissions re-read), plus the
// invariants the card is supposed to present honestly.
//
// The recorded blocker on R9.1 was that the display locked before the picker
// could be pressed. A SwiftUI Button cannot be pressed offscreen, but the card
// has no logic of its own beyond these calls: exercising them and asserting the
// resulting state proves the picker would render and apply the truth.
//
// Three states are tracked separately and all three matter:
//   allowed                  - may run with no prompt
//   confirmation_required    - permission engine allows it behind approval
//   restricted_by_preset     - the preset denies it outright
// So "operator is wider" cannot be checked on `allowed` alone: operator is
// about *reach*, and some capabilities it allows still require confirmation.
// The honest comparison counts "not restricted by the preset".
//
// It refuses to run against production: R9.1's own evidence records the preset
// API run once against a live backend, so a harness that could point at 8765
// by accident would be exactly the defect the rest of this tree forbids.

// MARK: - Refuse to run outside a disposable backend

let environment = ProcessInfo.processInfo.environment
let portText = environment["JARVIS_BACKEND_PORT"] ?? ""
guard let backendPort = Int(portText), !portText.isEmpty else {
    FileHandle.standardError.write(
        "REFUSED: JARVIS_BACKEND_PORT is unset. Point this at a disposable backend.\n"
        .data(using: .utf8)!)
    exit(2)
}
if backendPort == 8765 {
    FileHandle.standardError.write(
        "REFUSED: port 8765 is production. This check writes preset state.\n"
        .data(using: .utf8)!)
    exit(2)
}

func fail(_ message: String) -> Never {
    print("FAIL: \(message)")
    exit(1)
}

/// Capabilities the preset does not hold back, whether or not they prompt.
func reachable(_ p: APIModels.EffectivePermissions) -> Int {
    (p.states["allowed"] ?? 0) + (p.states["confirmation_required"] ?? 0)
}

func restricted(_ p: APIModels.EffectivePermissions) -> Int {
    (p.states["restricted_by_preset"] ?? 0) + (p.states["denied_globally"] ?? 0)
        + (p.states["denied_manually"] ?? 0)
}

let sem = DispatchSemaphore(value: 0)
var exitCode: Int32 = 0

Task {
    do {
        let api = APIClient.shared
        let device = "phone_main"

        // 0. A real person's own denial must survive every preset change. This
        //    is acceptance criterion 5, driven through the real policy route.
        let userDeniedTool = "write_clipboard"
        try await api.revokePermission(tool: userDeniedTool, device: device)

        // 1. What the picker lists.
        let presets = try await api.capabilityPresets()
        guard !presets.isEmpty else { fail("no presets returned") }
        let names = presets.map(\.preset).sorted()
        print("presets: \(names.joined(separator: ", "))")
        guard Set(names) == ["assistant", "custom", "observer", "operator"] else {
            fail("expected observer/assistant/operator/custom, got \(names)")
        }
        for p in presets {
            guard p.tool_count > 0 else { fail("\(p.preset) reports no tools") }
            guard !p.summary.isEmpty else { fail("\(p.preset) has no summary to show") }
            print("  \(p.preset): \(p.denied_count)/\(p.tool_count) restricted — \(p.summary)")
        }

        // 2. Start from custom so the first transition is a real widening.
        _ = try await api.applyPreset("custom", device: device)
        let before = try await api.effectivePermissions(device: device)
        let reachBefore = reachable(before)
        print("before: preset=\(before.preset) allowed=\(before.states["allowed"] ?? 0) "
              + "asks=\(before.states["confirmation_required"] ?? 0) "
              + "restricted=\(before.states["restricted_by_preset"] ?? 0) "
              + "reachable=\(reachBefore)/\(before.tool_count)")
        guard before.states.values.reduce(0, +) == before.tool_count else {
            fail("effective states do not add up to tool_count")
        }

        // 3. Assistant must be strictly wider than observer, and operator wider
        //    than assistant -- the escalation order the picker promises.
        _ = try await api.applyPreset("observer", device: device)
        let observer = try await api.effectivePermissions(device: device)
        _ = try await api.applyPreset("operator", device: device)
        let applied = try await api.applyPreset("assistant", device: device)
        let assistant = try await api.effectivePermissions(device: device)
        let reachObserver = reachable(observer)
        let reachAssistant = reachable(assistant)
        print("order: observer reachable=\(reachObserver), assistant reachable=\(reachAssistant)")
        guard reachObserver < reachAssistant else {
            fail("observer reachable=\(reachObserver) is not narrower than assistant's \(reachAssistant)")
        }
        guard applied.granted_anything != true else {
            fail("apply claimed to grant something; presets are denials only")
        }

        // 4. Operator is wider still and, going back, narrowing narrows.
        _ = try await api.applyPreset("operator", device: device)
        let operatorP = try await api.effectivePermissions(device: device)
        let reachOperator = reachable(operatorP)
        print("operator: preset=\(operatorP.preset) allowed=\(operatorP.states["allowed"] ?? 0) "
              + "asks=\(operatorP.states["confirmation_required"] ?? 0) "
              + "restricted=\(operatorP.states["restricted_by_preset"] ?? 0) "
              + "reachable=\(reachOperator)/\(operatorP.tool_count)")
        guard operatorP.preset == "operator" else {
            fail("engine reports preset \(operatorP.preset) after applying operator")
        }
        guard reachOperator > reachAssistant else {
            fail("operator reachable=\(reachOperator), not wider than assistant's \(reachAssistant)")
        }

        // 5. The emergency stop is never restricted by a preset.
        let stop = operatorP.capabilities.first { $0.tool == "emergency_stop" }
        guard let stop else { fail("emergency_stop missing from effective permissions") }
        guard stop.state != "restricted_by_preset" else {
            fail("a preset restricted the emergency stop")
        }
        print("emergency_stop: \(stop.state)")

        // 6. Acceptance criterion 5: the denial made in step 0 is still there,
        //    and still a hand-made one, not a preset's.
        let manual = operatorP.capabilities.first { $0.tool == userDeniedTool }
        guard let manual else { fail("\(userDeniedTool) missing from effective permissions") }
        guard manual.state == "denied_manually" else {
            fail("a user's own denial of \(userDeniedTool) reads as \(manual.state)")
        }
        print("manual denial preserved: \(userDeniedTool) = \(manual.state)")

        // 7. Narrowing back to observer must restrict again.
        _ = try await api.applyPreset("observer", device: device)
        let narrowed = try await api.effectivePermissions(device: device)
        print("narrowed: preset=\(narrowed.preset) reachable=\(reachable(narrowed))")
        guard narrowed.preset == "observer" else { fail("engine reports \(narrowed.preset)") }
        guard reachable(narrowed) < reachOperator else {
            fail("observer reachable=\(reachable(narrowed)), not narrower than operator's \(reachOperator)")
        }

        print("PASS: preset picker data path verified against the live backend")
    } catch {
        print("FAIL: \(error)")
        exitCode = 1
    }
    sem.signal()
}

sem.wait()
exit(exitCode)
