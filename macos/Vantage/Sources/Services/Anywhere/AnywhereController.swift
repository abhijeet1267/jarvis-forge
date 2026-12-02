import SwiftUI
import AppKit

/// Owns the Vantage Anywhere panel: one window, one shortcut, one execution path.
///
/// Lifecycle rules this class exists to enforce:
/// * the panel is created once and reused, so repeated shortcut presses cannot
///   accumulate windows;
/// * the Carbon registration happens once, in `start`, and is released in `stop`;
/// * opening focuses the field without activating a second app instance, and
///   closing restores whatever was in front before.
@MainActor
final class AnywhereController: ObservableObject {

    static let shared = AnywhereController()

    @Published var isPresented = false
    @Published private(set) var recent: [String] = []
    /// A request the palette handed to a full-window screen (a document question,
    /// say). Held until that screen takes it, so the palette never answers
    /// something that needs the screen's context.
    @Published var pendingPrefill: String?

    /// The last selection transform the panel ran, and how it stands.
    ///
    /// The palette shows `message` as its status line and, on success, the
    /// transformed text in a result card. It starts `.idle` so a freshly opened
    /// panel never shows a stale transform from the previous invocation.
    @Published private(set) var transform: TransformState = .idle

    let hotKey = GlobalHotKey()

    /// The panel's state for one selection transform.
    enum TransformState: Equatable {
        case idle
        /// A call is in flight for this action; the panel shows the label.
        case working(String)
        /// The backend transformed the selection. `truncated` is the backend's
        /// own flag: it transformed only the leading part of an oversized passage.
        case done(action: String, output: String, truncated: Bool)
        /// Nothing to transform, or the backend refused. The sentence is meant
        /// to be shown as-is — it is the server's `detail`, or this client's
        /// own explanation of a local refusal.
        case failed(String)
    }

    private var panel: AnywherePanel?

    /// The palette window, so the main-window registry can exclude it by
    /// identity. `canBecomeMain` cannot do that job: a real window answers false
    /// to it until it is on screen (measured), so gating registration on it
    /// would reject the main window itself.
    var panelWindow: NSWindow? { panel }
    private var previousApp: NSRunningApplication?
    private var started = false
    private let recentKey = "vantage.anywhere.recent"

    /// The palette talks to the same coordinator the screens do.
    private var coordinator: MacControlCoordinator { .shared }
    /// Lazily built so the palette never asks the filesystem for applications
    /// before it is first opened.
    private var resolver: AnywhereCommand?

    var flows: FlowStore { FlowStore.shared }

    private init() {
        if let stored = UserDefaults.standard.stringArray(forKey: recentKey) {
            recent = stored
        }
    }

    // MARK: - Lifecycle

    /// Called once from the app delegate after launch.
    func start() {
        guard !started else { return }
        started = true
        hotKey.register { [weak self] in self?.toggle() }
    }

    /// Called once on quit. Releases the hotkey and the Carbon handler so a
    /// relaunch cannot see two of either.
    func stop() {
        hotKey.shutdown()
        panel?.orderOut(nil)
        panel = nil
        started = false
    }

    @discardableResult
    func updateShortcut(_ spec: ShortcutSpec) -> Bool {
        hotKey.update(spec) { [weak self] in self?.toggle() }
    }

    // MARK: - Showing

    func toggle() {
        isPresented ? dismiss() : show()
    }

    func show() {
        // Remember what was in front so dismissing returns the person to it.
        if let front = NSWorkspace.shared.frontmostApplication,
           front.bundleIdentifier != Bundle.main.bundleIdentifier {
            previousApp = front
        }
        let panel = existingOrNewPanel()
        // Accessory so the palette can take keys without becoming a "real" app
        // window that shows up in the Dock or Cmd-Tab.
        NSApp.setActivationPolicy(.accessory)
        NSApp.activate(ignoringOtherApps: true)
        panel.makeKeyAndOrderFront(nil)
        isPresented = true
        NotificationCenter.default.post(name: .anywhereDidOpen, object: nil)
    }

    func dismiss() {
        panel?.orderOut(nil)
        isPresented = false
        // Hand focus back where it came from. If the previous app has gone, fall
        // back to letting macOS decide rather than activating nothing.
        if let previous = previousApp, !previous.isTerminated {
            previous.activate(options: [])
        }
        previousApp = nil
        NSApp.setActivationPolicy(.regular)
        NotificationCenter.default.post(name: .anywhereDidClose, object: nil)
    }

    /// Open the full window for anything the palette hands off (approvals, the
    /// flow editor, conversation). Deliberately the same app instance.
    ///
    /// The previous fallback was `NSApp.sendAction(newWindowForTab:)`, which is
    /// a tab-bar command rather than a window factory — it created nothing, so a
    /// closed window could never be restored. This now uses the one window
    /// lifecycle (`MainWindowRegistry`), which is also what the Dock-reopen
    /// delegate uses, so there is a single way a main window is made visible.
    func openMainWindow() {
        dismiss()
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        if MainWindowRegistry.shared.show() { return }
        // No window exists: rebuild it through the scene. `openWindow` needs an
        // environment this type does not have, so the app's own scene factory is
        // asked instead — the same one the Dock uses, so there is one path.
        MainWindowFactory.shared.requestNewWindow()
    }

    private func existingOrNewPanel() -> AnywherePanel {
        if let panel { return panel }
        let panel = AnywherePanel()
        panel.contentView = NSHostingView(rootView: AnywherePaletteView(controller: self))
        self.panel = panel
        return panel
    }

    // MARK: - Resolving

    func resolverInstance() -> AnywhereCommand {
        if let resolver { return resolver }
        let built = AnywhereCommand(
            applications: MacControlCoordinator.shared.installedApplications,
            store: flows,
            capture: CaptureRuntime.shared.store,
            openDocuments: { DocumentRuntime.shared.openDocumentNames })
        resolver = built
        return built
    }

    func remember(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        recent.removeAll { $0.caseInsensitiveCompare(trimmed) == .orderedSame }
        recent.insert(trimmed, at: 0)
        if recent.count > 8 { recent.removeLast(recent.count - 8) }
        UserDefaults.standard.set(recent, forKey: recentKey)
    }

    // MARK: - Selection transform

    /// Transform an explicitly-selected passage through the backend.
    ///
    /// `text` is the passage the person selected. It is passed in — this method
    /// never reads the clipboard, the focused window or the accessibility tree,
    /// which is the same privacy boundary `POST /context/transform` keeps on its
    /// side. An empty (or whitespace-only) selection is refused here, without a
    /// round trip, because the backend would answer it with a 422 that reads
    /// worse than a plain sentence.
    ///
    /// The call rides the shared authed client (`APIClient.shared.post`), so the
    /// token and `Origin` are attached by the one request path every other call
    /// uses. A model call can take longer than the client's 8s default, so the
    /// turn gets the same 60s ceiling a conversation turn does.
    func transformSelection(_ text: String, action: APIModels.ContextAction,
                            targetLanguage: String? = nil) async {
        let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else {
            transform = .failed("Nothing is selected, so there is nothing to \(action.rawValue).")
            return
        }
        transform = .working("\(action.displayName)…")
        let request = APIModels.ContextTransformRequest(
            text: text, action: action.rawValue, targetLanguage: targetLanguage)
        do {
            let reply: APIModels.ContextTransformResponse =
                try await APIClient.shared.post("/context/transform", body: request,
                                                timeout: 60,
                                                as: APIModels.ContextTransformResponse.self)
            // A 200 with `ok: false` means no model answered. Show the server's
            // own sentence rather than an empty result that reads as success.
            guard reply.ok else {
                transform = .failed(reply.error ?? "The selection was not transformed.")
                return
            }
            let output = (reply.output ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !output.isEmpty else {
                transform = .failed("The backend returned no transformed text.")
                return
            }
            transform = .done(action: action.rawValue, output: output,
                              truncated: reply.truncated ?? false)
        } catch {
            transform = .failed(Self.describe(error))
        }
    }

    /// Transform a passage the OS handed us (a Services-menu selection), showing
    /// the result in the palette.
    ///
    /// This is the capture path that was missing: the transform call existed but
    /// nothing fed it a selection. The Services menu is the explicit, user-driven
    /// way to hand selected text to another app — no polling, no silent
    /// monitoring, no Accessibility grant beyond what the menu itself requires.
    /// The panel shows the same `TransformState` the rest of the app uses.
    func transformCaptured(_ text: String, action: APIModels.ContextAction) {
        // A fresh selection starts clean: never show a previous transform while
        // the new one is in flight.
        transform = .idle
        show()
        Task { await transformSelection(text, action: action) }
    }

    /// The action a Services `NSUserData` names, defaulting to explain.
    ///
    /// A pure mapping so the delegate's `@objc` handler and a test share the
    /// exact same decode rather than two copies that could drift.
    nonisolated static func serviceAction(from userData: String) -> APIModels.ContextAction {
        switch userData {
        case "summarize": return .summarize
        case "rewrite":   return .rewrite
        case "translate": return .translate
        case "extract":   return .extract
        default:          return .explain
        }
    }

    /// One sentence for a failed transform, safe to show.
    ///
    /// A 422 is the backend's own refusal (empty selection, unknown action) and
    /// its `detail` is the better message; `APIError.httpError` already carries
    /// it. A 401 borrows the client's token-file hint, which names the actual
    /// file in use — "not authorized" alone sends a person to the wrong path.
    private static func describe(_ error: Error) -> String {
        guard let apiError = error as? APIError else {
            return error.localizedDescription
        }
        switch apiError {
        case .httpError(_, let detail) where !detail.isEmpty:
            return detail
        default:
            return apiError.localizedDescription
        }
    }
}

extension Notification.Name {
    static let anywhereDidOpen = Notification.Name("vantage.anywhere.open")
    static let anywhereDidClose = Notification.Name("vantage.anywhere.close")
}

/// A borderless, non-activating panel that can still take keyboard focus.
///
/// `NSPanel` with `.nonactivatingPanel` would refuse key status for typing, so
/// this uses a normal panel that hides its title bar and closes on Escape. It is
/// not `.floating` permanently — floating would sit over every app after it is
/// dismissed.
final class AnywherePanel: NSPanel {
    init() {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 620, height: 420),
                   styleMask: [.titled, .fullSizeContentView, .closable],
                   backing: .buffered, defer: false)
        titleVisibility = .hidden
        titlebarAppearsTransparent = true
        isMovableByWindowBackground = true
        standardWindowButton(.closeButton)?.isHidden = true
        standardWindowButton(.miniaturizeButton)?.isHidden = true
        standardWindowButton(.zoomButton)?.isHidden = true
        level = .floating
        collectionBehavior = [.transient, .moveToActiveSpace, .fullScreenAuxiliary]
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
    }

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    /// Centre it near the top of the screen the person is looking at, which is
    /// where a command palette is expected.
    override func center() {
        guard let screen = NSScreen.main else { return super.center() }
        let visible = screen.visibleFrame
        let size = frame.size
        setFrameOrigin(NSPoint(x: visible.midX - size.width / 2,
                               y: visible.maxY - size.height - 120))
    }
}