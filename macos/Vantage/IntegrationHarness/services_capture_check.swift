import AppKit
import Foundation

// Drive the Services selected-text capture path the way macOS does: put a
// passage on a pasteboard, decode the Services action, and run the real
// transform through the live AnywhereController against a real backend.
//
// The `@objc` delegate handler is a two-line wrapper over exactly these calls
// (serviceAction(from:) then transformCaptured), so this exercises the real
// path without depending on the @main file the harness excludes.
//
// Refuses a production port; the runner points it at a throwaway backend.

let env = ProcessInfo.processInfo.environment
let portText = env["JARVIS_BACKEND_PORT"] ?? ""
guard let port = Int(portText), !portText.isEmpty, port != 8765 else {
    FileHandle.standardError.write("REFUSED: set JARVIS_BACKEND_PORT to a disposable non-8765 port\n".data(using: .utf8)!)
    exit(2)
}

func fail(_ m: String) -> Never { print("FAIL: \(m)"); exit(1) }

let app = NSApplication.shared
app.setActivationPolicy(.accessory)

@MainActor
func runCheck() async {
    let controller = AnywhereController.shared

    @MainActor
    func waitForSettle(timeout: TimeInterval) async -> AnywhereController.TransformState {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if case .done = controller.transform { return controller.transform }
            if case .failed = controller.transform { return controller.transform }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        return controller.transform
    }

    @MainActor
    func run(_ userData: String, text: String) async -> AnywhereController.TransformState {
        let pboard = NSPasteboard(name: NSPasteboard.Name("vantage-services-check"))
        pboard.clearContents()
        pboard.setString(text, forType: .string)
        let action = AnywhereController.serviceAction(from: userData)
        let captured = pboard.string(forType: .string) ?? ""
        controller.transformCaptured(captured, action: action)
        return await waitForSettle(timeout: 90)
    }

    switch await run("summarize", text: "Vantage is a personal AI operating system that runs on your Mac and keeps data local.") {
    case .done(let action, let output, _):
        guard action == "summarize" else { fail("wrong action echoed: \(action)") }
        guard !output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { fail("empty output") }
        print("summarize -> \(output.prefix(80))")
    case .failed(let why):
        fail("summarize failed: \(why)")
    default:
        fail("summarize did not settle")
    }

    switch await run("explain", text: "   ") {
    case .failed:
        print("empty selection -> refused (correct)")
    default:
        fail("an empty selection was not refused")
    }

    print("PASS: Services selected-text capture drives a real transform")
    exit(0)
}

Task { await runCheck() }
app.run()