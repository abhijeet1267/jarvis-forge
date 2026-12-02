import AppKit
import SwiftUI

// C7 native-acceptance renderer: host the REAL SwiftUI view for one screen
// against a running backend, draw it offscreen, write a PNG, and fail loudly
// when the result is blank.
//
// This is NOT a screen capture and NOT an interaction test. Reading a window
// from the screen needs the Screen Recording grant and synthetic clicks need
// Accessibility; this process has neither and must not take one. What the PNG
// proves is that the real view code lays out and draws against a real backend
// (the one `run_c7_views_render.sh` starts on a scratch JARVIS_HOME).
//
// Usage: render_c7_views.swift <out.png> <view>
// Exit codes: 0 rendered; 1 blank/encode/write failure; 2 unknown view.

let args = CommandLine.arguments
let out = args.count > 1 ? args[1] : "artifacts/c7-native/view.png"
let which = args.count > 2 ? args[2] : "home"

// Sized per view. The palette is a compact 620x420 panel by its own frame, and
// the conversation sidebar is a full-height column; a single blanket size would
// clip one and float the other in empty space.
var width: CGFloat = 1180, height: CGFloat = 1000
switch which {
case "anywhere": width = 900; height = 620
default: break
}

let root: AnyView
switch which {
case "home":             root = AnyView(HomeView())
case "ai-workspace":     root = AnyView(CommandCenterView())
case "conversations":    root = AnyView(ConversationSidebar(selectedId: Binding<String?>.constant(nil)))
case "developer-studio": root = AnyView(DeveloperTeamView())
case "mission-center":   root = AnyView(MissionControlView())
case "approvals":        root = AnyView(ApprovalsView())
case "voice-operator":   root = AnyView(VoiceOperatorV2View())
case "anywhere":         root = AnyView(AnywherePaletteView(controller: AnywhereController.shared))
case "create-studio":    root = AnyView(CreateStudioView())
case "research":         root = AnyView(ResearchView())
case "devices":          root = AnyView(DevicesView())
case "connections":      root = AnyView(ConnectionsView())
case "settings":         root = AnyView(SettingsView())
case "owner-acceptance": root = AnyView(OwnerAcceptanceCenterView())
case "data-studio":      root = AnyView(DataStudioView())
case "interop":          root = AnyView(InteropConnectionsView())
default:
    FileHandle.standardError.write("unknown view \(which)\n".data(using: .utf8)!)
    exit(2)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
// Light-first, matching VantageTheme: the earlier harnesses forced dark and
// never showed what the app actually draws.
let appearance = NSAppearance(named: .aqua)
app.appearance = appearance
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height),
                      styleMask: [.borderless], backing: .buffered, defer: false)
window.appearance = appearance
window.backgroundColor = NSColor(calibratedWhite: 0.98, alpha: 1)
window.isReleasedWhenClosed = false

let host = NSHostingView(rootView: root
    .frame(width: width, height: height)
    .background(V.background)
    .preferredColorScheme(.light))
host.frame = NSRect(x: 0, y: 0, width: width, height: height)
window.contentView = host
window.orderFrontRegardless()

// Long enough for the async loads against the real backend to land and lay out.
let deadline = Date().addingTimeInterval(8)
while Date() < deadline { RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.05)) }

guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else {
    FileHandle.standardError.write("FAIL \(which): no bitmap rep\n".data(using: .utf8)!)
    exit(1)
}
host.cacheDisplay(in: host.bounds, to: rep)

/// Distinct sampled colours. A PNG of a blank rectangle is one colour; a real
/// screen carries text, rules and controls. Same rule the voice-operator render
/// uses, kept here so a regression to a blank draw fails this harness instead
/// of producing a plausible-looking file.
func distinctSampleColours(_ rep: NSBitmapImageRep) -> Int {
    let w = rep.pixelsWide, h = rep.pixelsHigh
    guard w > 0, h > 0 else { return 0 }
    var seen = Set<String>()
    for y in stride(from: 0, to: h, by: max(1, h / 60)) {
        for x in stride(from: 0, to: w, by: max(1, w / 60)) {
            guard let c = rep.colorAt(x: x, y: y)?.usingColorSpace(.deviceRGB) else { continue }
            // Quantise to ~1/32 so antialiasing noise is not counted as content.
            let key = "\(Int(c.redComponent * 32))-\(Int(c.greenComponent * 32))-\(Int(c.blueComponent * 32))"
            seen.insert(key)
        }
    }
    return seen.count
}

let colours = distinctSampleColours(rep)
guard let png = rep.representation(using: .png, properties: [:]) else {
    FileHandle.standardError.write("FAIL \(which): PNG encode failed\n".data(using: .utf8)!)
    exit(1)
}
do {
    try png.write(to: URL(fileURLWithPath: out))
} catch {
    FileHandle.standardError.write("FAIL \(which): write \(out): \(error)\n".data(using: .utf8)!)
    exit(1)
}

if colours < 3 {
    FileHandle.standardError.write(
        "BLANK \(which): only \(colours) distinct sampled colours in \(out)\n".data(using: .utf8)!)
    exit(1)
}
print("wrote \(out)  view=\(which)  \(Int(width))x\(Int(height))  distinct_sample_colours=\(colours)")
exit(0)
