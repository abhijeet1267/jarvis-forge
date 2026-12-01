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
case "research": root = AnyView(ResearchView())
case "coding": root = AnyView(CodingWorkflowHost(
    loadAvailability: {
        let a = try await APIClient.shared.codingAvailability()
        let perPath = (a.backends ?? []).map { "\($0.label): \($0.available ? "ready" : "unavailable")" }
        let detail = ([a.detail ?? ""] + perPath).filter { !$0.isEmpty }.joined(separator: " · ")
        return CodingBackendStatus(available: a.available, detail: detail, agent: a.agent,
                                   requiresApproval: a.requires_approval ?? true, workspaces: [])
    },
    propose: { workspacePath, goal in
        let ws = try await APIClient.shared.openWorkspace(path: workspacePath)
        let r = try await APIClient.shared.proposeCodeFix(workspaceID: ws.workspace_id, goal: goal)
        let rec = r.proposal
        return CodingProposal(id: rec?.proposal_id ?? r.path, path: rec?.path ?? r.path,
                              diff: rec?.diff ?? r.diff, summary: r.summary,
                              applies: rec != nil, reason: r.reason,
                              old: rec?.old ?? "", new: rec?.new ?? "",
                              proposalDigest: rec?.proposal_digest ?? "",
                              proposalID: rec?.proposal_id ?? "",
                              workspaceID: ws.workspace_id)
    },
    apply: { proposal in
        do {
            if proposal.workspaceID.isEmpty || proposal.proposalID.isEmpty {
                return CodingApplyResult(ok: false, message: nil,
                                         error: "this proposal has no server id to apply; re-propose the fix",
                                         backup: nil, changedFiles: [])
            }
            _ = try await APIClient.shared.decideProposal(workspaceID: proposal.workspaceID,
                                                          proposalID: proposal.proposalID, approve: true)
            let r = try await APIClient.shared.applyProposal(workspaceID: proposal.workspaceID,
                                                             proposalID: proposal.proposalID)
            return CodingApplyResult(ok: r.ok, message: r.backup.map { "Applied. Backup: \($0)" },
                                     error: r.ok ? nil : "the change did not apply",
                                     backup: r.backup, changedFiles: [proposal.path])
        } catch {
            return CodingApplyResult(ok: false, message: nil, error: error.localizedDescription,
                                     backup: nil, changedFiles: [])
        }
    }))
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