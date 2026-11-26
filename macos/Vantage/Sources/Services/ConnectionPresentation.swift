import SwiftUI

/// The one description of the backend connection the whole app renders.
///
/// Home, the Command Center toolbar, Settings and the sidebar footer each used
/// to switch on `BackendManager.State` themselves, and each had drifted: one
/// said "Error", another "Backend Down", a third printed the raw identity
/// refusal sentence. The brief requires the surfaces to agree, so the mapping
/// lives here once and every surface reads this value.
///
/// It is a pure function of published state, which keeps it testable and means
/// a new state fails to compile in one place instead of silently rendering a
/// blank chip in four.
struct ConnectionPresentation: Equatable {
    /// The nine states the product distinguishes. Kept as its own enum rather
    /// than reusing `BackendManager.State` because the product needs states the
    /// process model does not have (Restart Required, Backend Conflict,
    /// Authentication Failed) and must not expose the process model's raw
    /// strings to people.
    enum Kind: Equatable {
        case connected
        case starting
        case reconnecting
        case recovering(attempt: Int)
        case stopped
        case restartRequired
        case backendConflict
        case authenticationFailed
        case recoveryFailed
    }

    let kind: Kind
    /// One short sentence. Never a raw technical error: the detail belongs in
    /// the diagnostics panel.
    let label: String
    /// A sentence explaining what to do next, or what is happening.
    let help: String
    /// The dot colour. Green connected, gold/amber recovering, restrained red
    /// failure, silver stopped — per the Aurora status rules.
    let colour: Color
    /// Whether a lifecycle action can run from this state at all.
    let isActionable: Bool

    var isConnected: Bool { kind == .connected }
    var isBusy: Bool {
        switch kind {
        case .starting, .reconnecting, .recovering: return true
        default: return false
        }
    }
    /// A failure the person can act on. The recovery card is shown for exactly
    /// these.
    var needsRecovery: Bool {
        switch kind {
        case .recoveryFailed, .backendConflict, .authenticationFailed, .stopped,
             .restartRequired:
            return true
        default:
            return false
        }
    }

    /// Short label for the toolbar/sidebar chip.
    var shortLabel: String {
        switch kind {
        case .connected: return "Connected"
        case .starting: return "Starting…"
        case .reconnecting: return "Reconnecting…"
        case .recovering(let attempt): return "Recovering \(attempt)/\(BackendManager.Supervision.maxAttempts)"
        case .stopped: return "Stopped"
        case .restartRequired: return "Restart required"
        case .backendConflict: return "Backend conflict"
        case .authenticationFailed: return "Authentication failed"
        case .recoveryFailed: return "Recovery failed"
        }
    }

    /// The dot colour for a status row, in Aurora's vocabulary.
    var statusTint: Color {
        switch kind {
        case .connected: return V.success
        case .starting, .reconnecting: return V.azure
        case .recovering: return V.goldText
        case .recoveryFailed, .authenticationFailed: return V.danger
        case .backendConflict, .restartRequired: return V.warning
        case .stopped: return V.textTertiary
        }
    }
}

// MARK: - Derivation

extension ConnectionPresentation {

    /// Build the presentation from the manager's published facts.
    ///
    /// Precedence is deliberate and is the correction the brief asks to keep:
    /// **identity outranks health**. A backend whose `/health` answers but whose
    /// identity was refused is a conflict, never "Connected".
    ///
    /// - `identityRefusedKind` is `.conflict` when identity named a different
    ///   checkout/profile, `.auth` when the token was rejected.
    @MainActor
    init(backend: BackendManager) {
        // 1. Identity refusal outranks everything else. `/health` answering does
        //    not make a foreign backend ours.
        if let refusal = backend.identityRefusal {
            switch refusal {
            case .conflict:
                self.init(kind: .backendConflict,
                          label: "Another backend is using this port",
                          help: "Vantage will not attach to a backend it cannot prove is its own. "
                              + "Stop that backend, or restart Vantage's own.")
            case .authenticationFailed:
                self.init(kind: .authenticationFailed,
                          label: "The backend rejected this app's credentials",
                          help: "The backend is running but did not accept this app's token. "
                              + "Restart the backend, or check the token file.")
            case .olderBuild:
                self.init(kind: .restartRequired,
                          label: "Restart required",
                          help: "The running backend is older than this app and cannot report its "
                              + "identity. Restart it to load the current build.")
            }
            return
        }

        // 2. A stale-but-ours backend is connected with a warning.
        if case .running = backend.state, backend.stale {
            self.init(kind: .restartRequired,
                      label: "Restart required",
                      help: "The running backend is older than the code on disk. Restart it to load "
                          + "the current build.")
            return
        }

        // 3. The process model.
        switch backend.state {
        case .running:
            self.init(kind: .connected,
                      label: "Connected",
                      help: "Authenticated against the local backend.")
        case .starting:
            self.init(kind: .starting,
                      label: "Starting…",
                      help: "The backend process is coming up.")
        case .checking:
            self.init(kind: .reconnecting,
                      label: "Reconnecting…",
                      help: "Looking for a running backend.")
        case .recovering(let attempt):
            self.init(kind: .recovering(attempt: attempt),
                      label: "Recovering…",
                      help: "The backend stopped unexpectedly. Restarting it (attempt \(attempt) of "
                          + "\(BackendManager.Supervision.maxAttempts)).")
        case .stopped(let reason):
            self.init(kind: .stopped,
                      label: "Stopped",
                      help: reason.isEmpty ? "The backend is not running." : reason)
        case .unknown:
            self.init(kind: .stopped,
                      label: "Not connected",
                      help: "Vantage has not checked the backend yet.")
        case .error:
            // Automatic recovery spent its budget. This is the one error the
            // product names as its own state, because it has a specific remedy.
            if backend.supervisionIsExhausted {
                self.init(kind: .recoveryFailed,
                          label: "Recovery failed",
                          help: "Backend recovery unsuccessful. Retry the connection or restart "
                              + "the backend.")
            } else {
                // A recoverable outage: the poll is still trying.
                self.init(kind: .reconnecting,
                          label: "Reconnecting…",
                          help: "The backend is not answering yet. Vantage keeps trying.")
            }
        }
    }

    private init(kind: Kind, label: String, help: String) {
        self.kind = kind
        self.label = label
        self.help = help
        self.isActionable = kind != .connected
        switch kind {
        case .connected: self.colour = V.success
        case .starting, .reconnecting: self.colour = V.azure
        case .recovering: self.colour = V.goldText
        case .recoveryFailed, .authenticationFailed: self.colour = V.danger
        case .backendConflict, .restartRequired: self.colour = V.warning
        case .stopped: self.colour = V.textTertiary
        }
    }
}
