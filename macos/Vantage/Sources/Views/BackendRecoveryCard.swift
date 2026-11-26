import SwiftUI
import AppKit

/// The recovery surface. One view, one set of controls, used by Home, the
/// Command Center, Settings and the sidebar footer — so the app cannot offer
/// "Retry" in one place and a dead "Connect" in another.
///
/// It renders `ConnectionPresentation` (the single state model) and calls the
/// single set of `BackendManager` controls. Nothing here decides policy: which
/// controls exist comes from `availableControls`, whether they are enabled comes
/// from `controlsEnabled`, and the wording comes from the presentation.
struct BackendRecoveryCard: View {
    @ObservedObject var backend: BackendManager

    /// The copy feedback ("Copied") is anchored to the control that produced it.
    @State private var copied = false
    @State private var showDiagnostics = false
    @State private var confirmingStop = false

    private var presentation: ConnectionPresentation {
        ConnectionPresentation(backend: backend)
    }

    /// Show only while something needs the person's attention, or while the
    /// diagnostics panel they opened is still open.
    private var isVisible: Bool {
        presentation.needsRecovery || showDiagnostics
    }

    var body: some View {
        if isVisible {
            VStack(alignment: .leading, spacing: V.Space.s) {
                headerRow
                Text(presentation.help)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                if backend.isLifecycleBusy, let label = backend.lifecycleBusyLabel {
                    HStack(spacing: V.Space.xs) {
                        ProgressView().controlSize(.small)
                        Text(label)
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                    }
                }
                controlRow
                if let outcome = backend.lastLifecycleOutcome, !outcome.isEmpty {
                    Text(outcome)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if showDiagnostics {
                    diagnosticsPanel
                }
            }
            .padding(V.Space.m)
            .background(V.elevated)
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                    .strokeBorder(presentation.colour.opacity(0.28), lineWidth: 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
            .accessibilityElement(children: .contain)
            .accessibilityLabel("Backend status: \(presentation.label)")
            .vConfirm(
                "Stop Backend?",
                message: "Vantage stops the backend it can prove is this checkout's or this app's. "
                    + "Conversations, memory and settings are stored on disk and are not affected. "
                    + "Use Start Backend when you want it running again.",
                confirm: "Stop",
                isPresented: $confirmingStop,
                destructive: true
            ) {
                Task { await backend.stopBackendForUser() }
            }
        }
    }

    private var headerRow: some View {
        HStack(spacing: V.Space.xs) {
            Circle()
                .fill(presentation.colour)
                .frame(width: 7, height: 7)
            Text(presentation.label)
                .font(V.Font.cardTitle)
                .foregroundStyle(V.text)
            Spacer(minLength: 0)
            if case .recovering(let attempt) = presentation.kind {
                // The real attempt count, never a fabricated percentage.
                Text("\(attempt) of \(BackendManager.Supervision.maxAttempts)")
                    .font(V.Font.caption)
                    .foregroundStyle(V.goldText)
                    .monospacedDigit()
            }
        }
    }

    /// The controls, in the order `availableControls` gives. Primary action
    /// first, diagnostics last.
    private var controlRow: some View {
        FlowingControls {
            ForEach(backend.availableControls) { control in
                controlButton(control)
            }
        }
    }

    @ViewBuilder
    private func controlButton(_ control: BackendManager.RecoveryControl) -> some View {
        switch control {
        case .retry:
            Button(control.title) {
                Task { await backend.retryConnection() }
            }
            .buttonStyle(VPrimaryButtonStyle())
            .controlSize(.small)
            .disabled(!backend.controlsEnabled)
            .help("Starts a fresh bounded recovery episode. If it fails again, Restart Backend is the next step.")

        case .start:
            Button(control.title) {
                Task { await backend.restartBackend() }
            }
            .buttonStyle(VPrimaryButtonStyle())
            .controlSize(.small)
            .disabled(!backend.controlsEnabled)
            .help("Starts the backend. Uses the same ownership proof as every other lifecycle action.")

        case .restart:
            Button(control.title) {
                Task { await backend.restartBackend() }
            }
            .buttonStyle(VSecondaryButtonStyle())
            .controlSize(.small)
            .disabled(!backend.controlsEnabled)
            .help("Stops the backend and starts the current build. Refuses a backend it cannot prove is ours.")

        case .stop:
            Button(control.title) {
                confirmingStop = true
            }
            .buttonStyle(VSecondaryButtonStyle())
            .controlSize(.small)
            .disabled(!backend.controlsEnabled)
            .help("Stops the backend. Only offered for a backend this app can prove is its own.")

        case .viewDiagnostics:
            Button(showDiagnostics ? "Hide Diagnostics" : control.title) {
                withAnimation(.easeInOut(duration: 0.18)) { showDiagnostics.toggle() }
            }
            .buttonStyle(VQuietButtonStyle(tint: V.textSecondary))
            .controlSize(.small)
            .help("The exact backend facts: identity, health, lifecycle state and recent trace.")

        case .copyDiagnostics:
            Button(copied ? "Copied" : control.title) {
                let pb = NSPasteboard.general
                pb.clearContents()
                pb.setString(backend.diagnosticsReport(), forType: .string)
                copied = true
                Task {
                    try? await Task.sleep(nanoseconds: 1_800_000_000)
                    copied = false
                }
            }
            .buttonStyle(VQuietButtonStyle(tint: V.textSecondary))
            .controlSize(.small)
            .help("Copies a plain-text report you can paste into a message.")
        }
    }

    private var diagnosticsPanel: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Rectangle().fill(V.divider).frame(height: 1)
            ScrollView {
                Text(backend.diagnosticsReport())
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(V.textSecondary)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(V.Space.xs)
            }
            .frame(maxHeight: 220)
            .background(V.surfaceAlt)
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
        }
    }
}

/// A simple wrapping row for controls: the sidebar is narrow and the card can
/// hold up to four actions, so they wrap instead of truncating.
private struct FlowingControls<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        // A horizontal scroll keeps every control reachable at any width without
        // inventing a layout engine. The card is never the primary surface, so
        // this is the smallest thing that cannot clip a button.
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: V.Space.xs) {
                content
            }
        }
    }
}
