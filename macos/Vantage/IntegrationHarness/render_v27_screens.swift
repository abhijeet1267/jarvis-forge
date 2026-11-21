import AppKit
import SwiftUI

// Render each V27 screen offscreen against a real backend.
//
// Why offscreen rather than a screen capture: reading a window from the screen
// needs the Screen Recording grant, which this process does not have and must
// not take on the user's behalf. `bitmapImageRepForCachingDisplay` draws the
// view hierarchy the app itself builds, so what lands in the PNG is the real
// view code talking to the real backend — not a mock.
//
// The port is read from JARVIS_BACKEND_PORT so this can be pointed at a
// disposable backend and can never reach the production one by default.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let width: CGFloat = 1180, height: CGFloat = 820
let appearance = NSAppearance(named: .darkAqua)
app.appearance = appearance
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height),
                      styleMask: [.borderless], backing: .buffered, defer: false)
window.appearance = appearance
window.backgroundColor = NSColor(calibratedWhite: 0.07, alpha: 1)
window.isReleasedWhenClosed = false

let which = CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : "voice"
let root: AnyView
switch which {
case "voice": root = AnyView(VoiceOperatorV2View())
case "approvals": root = AnyView(ApprovalsView())
case "missions": root = AnyView(MissionControlView())
case "assurance": root = AnyView(OutcomeAssuranceView())
case "desktop": root = AnyView(DesktopOperatorView())
case "attention": root = AnyView(AttentionCenterView())
default:
    FileHandle.standardError.write("unknown view \(which)\n".data(using: .utf8)!)
    exit(2)
}

let host = NSHostingView(rootView: root
    .frame(width: width, height: height)
    .background(Color(white: 0.07))
    .preferredColorScheme(.dark))
host.frame = NSRect(x: 0, y: 0, width: width, height: height)
window.contentView = host
window.orderFrontRegardless()

// Long enough for the async loads against the real backend to land and lay out.
let deadline = Date().addingTimeInterval(8)
while Date() < deadline { RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.05)) }

guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { exit(1) }
host.cacheDisplay(in: host.bounds, to: rep)
guard let png = rep.representation(using: .png, properties: [:]) else { exit(1) }
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "artifacts/v27.png"
try? png.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
exit(0)