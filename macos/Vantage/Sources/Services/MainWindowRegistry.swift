import SwiftUI
import AppKit

/// The main window, tracked outside SwiftUI so Dock reopen can restore it.
///
/// SwiftUI's `WindowGroup` on macOS 13+ gives no supported way to ask "show the
/// window again" after the person closed it. `NSApp.sendAction(newWindowForTab:)`
/// — the previous attempt — is a tab-bar command, not a window factory, so it
/// did nothing and the Dock click left the app running with no interface. The
/// measurable consequence: close the window, click the Dock icon, and nothing
/// happens; only quitting and relaunching brought the UI back.
///
/// The fix is to remember the real `NSWindow` and show it again. Attaching an
/// `NSViewRepresentable` reader to the content view captures the window once,
/// on the main actor, without creating a second one.

/// The scene id lives outside `VantageApp` because the integration harnesses
/// compile `Sources/` themselves and exclude `VantageApp.swift` for carrying
/// `@main`. A constant defined there left every glob-based harness unable to
/// compile the moment this file began referring to it.
enum MainWindowScene {
    static let id = "vantage-main"
}

@MainActor
final class MainWindowRegistry {
    static let shared = MainWindowRegistry()

    private weak var window: NSWindow?

    private init() {}

    /// Called from the window reader when SwiftUI finishes installing the view
    /// in a window. Idempotent: the same window arrives more than once as the
    /// scene re-renders.
    ///
    /// Deliberately does NOT gate on `canBecomeMain`. Measured: a titled window
    /// answers `false` to it until it has been ordered on screen, and
    /// `viewDidMoveToWindow` fires *before* SwiftUI orders the window front — so
    /// gating on it would reject the real main window and the Dock click would
    /// have nothing to restore. The palette is excluded by identity instead: it
    /// is a specific borderless panel, not "any window that cannot become main".
    func register(_ window: NSWindow) {
        guard window !== AnywhereController.shared.panelWindow else { return }
        self.window = window
    }

    /// Show the main window, restoring it if it is minimized or closed.
    ///
    /// Returns `true` when a live window object exists, which is the signal the
    /// delegate needs: it restores rather than asking SwiftUI for a second one.
    ///
    /// Measured behaviour of `NSWindow` (probe on macOS 26, both ownership
    /// shapes):
    ///   * `windowNumber` does NOT change on close — it stays at its old value,
    ///     so it cannot tell "closed" from "hidden";
    ///   * a weak reference to a closed window is NOT nilled, because AppKit's
    ///     own window machinery keeps it alive;
    ///   * `isVisible` goes `false` on close and `true` again after
    ///     `makeKeyAndOrderFront`.
    ///
    /// So the object is genuinely reusable, and the restore is a plain
    /// `makeKeyAndOrderFront`. An earlier version of this method tested
    /// `windowNumber > 0`, which was always true and would have reported
    /// "restored" while showing nothing — the same silent failure as the
    /// original defect.
    @discardableResult
    func show() -> Bool {
        guard let window else { return false }
        if window.isMiniaturized {
            window.deminiaturize(nil)
        }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        return true
    }

    /// Whether a remembered window exists. Used by the reopen decision.
    var hasWindow: Bool { window != nil }

    /// Drop the reference when the window really closes, so a stale object is
    /// not shown. A SwiftUI `WindowGroup` may hand back the same window later.
    func forget(_ window: NSWindow) {
        if self.window === window { self.window = nil }
    }
}

/// Captures the hosting `NSWindow` for `MainWindowRegistry`.
///
/// Zero-size and non-interactive: it reports the window and nothing else, so it
/// cannot affect layout or take focus.
struct MainWindowReader: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let view = WindowReportingView()
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}

    final class WindowReportingView: NSView {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard let window else { return }
            MainWindowRegistry.shared.register(window)
        }
    }
}

/// Installs the scene's own window opener into `MainWindowFactory`.
///
/// `openWindow(id:)` exists only as a `Scene` environment value, so it has to be
/// captured from inside a view that lives in that scene. This view does that
/// once and renders nothing.
struct WindowOpenerInstaller: View {
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .onAppear {
                MainWindowFactory.shared.openNewWindow = {
                    openWindow(id: MainWindowScene.id)
                }
            }
    }
}

/// The one place a *new* main window is requested.
///
/// SwiftUI's `openWindow` is only reachable from inside a `Scene` body via the
/// environment, which is not available from `AnywhereController` or the
/// delegate. Rather than re-entering the delegate (which can recurse) or posting
/// a notification nothing guarantees is observed, the app installs its scene's
/// own opener here once, and every other caller uses it. One path, no recursion.
@MainActor
final class MainWindowFactory {
    static let shared = MainWindowFactory()

    /// Set from the scene via `WindowOpenerInstaller`.
    var openNewWindow: (() -> Void)?

    private var isOpening = false

    /// Ask SwiftUI for a window. Guarded so a rapid double Dock click cannot
    /// queue two windows while the first is still being installed.
    func requestNewWindow() {
        guard !isOpening else { return }
        guard let openNewWindow else { return }
        isOpening = true
        openNewWindow()
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 300_000_000)
            self.isOpening = false
        }
    }
}
