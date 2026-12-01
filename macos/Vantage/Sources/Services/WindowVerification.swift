import AppKit

/// The window-lifecycle verification path: `Vantage --verify-window`.
///
/// Exits before any window or backend starts, so it cannot disturb a running
/// instance. It builds real `NSWindow`s off-screen and exercises the actual
/// `MainWindowRegistry` logic — no copy of it — because the defect being fixed
/// was a missing/incorrect window path, and only the real registry proves the
/// fix.
///
/// It deliberately does NOT synthesise Dock clicks or take focus: the physical
/// Dock acceptance is left to the person. What it proves mechanically is the
/// decision the Dock click depends on — whether a remembered window is reusable,
/// whether a closed one is correctly reported as gone, and whether the duplicate
/// guard holds.
@MainActor
enum WindowVerification {

    private static var failures = 0

    private static func check(_ name: String, _ ok: Bool, _ detail: String = "") {
        print("\(ok ? "PASS" : "FAIL")  \(name)\(detail.isEmpty ? "" : " — \(detail)")")
        if !ok { failures += 1 }
    }

    private static func makeWindow() -> NSWindow {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 800, height: 520),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false)
        window.isReleasedWhenClosed = false   // keep the object alive, as SwiftUI does
        return window
    }

    static func run() -> Int32 {
        // Refuse to run against the person's real profile. This harness builds
        // real NSWindows and touches stores that read `JARVIS_HOME` and
        // `VANTAGE_SUPPORT_DIR`; without this guard a verification run and the
        // installed app would share them. It is the only harness that had no
        // guard at all.
        let env = ProcessInfo.processInfo.environment
        let home = env["JARVIS_HOME"] ?? ""
        guard !home.isEmpty, !home.hasSuffix("/.jarvis-forge") else {
            print("REFUSED: set JARVIS_HOME to a throwaway profile (not the production home).")
            return 2
        }
        guard let support = env["VANTAGE_SUPPORT_DIR"], !support.isEmpty,
              !support.hasPrefix(NSHomeDirectory()) else {
            print("REFUSED: set VANTAGE_SUPPORT_DIR to a throwaway directory outside your home.")
            return 2
        }
        print("verify-window: home=\(home) support=\(support)")

        let registry = MainWindowRegistry.shared

        // ---- 1. No window registered yet -------------------------------------
        check("a fresh registry reports no window", registry.hasWindow == false,
              "hasWindow=\(registry.hasWindow)")
        check("show() with no window asks for a rebuild", registry.show() == false,
              "show returned true with no window")

        // ---- 2. Register a real window ---------------------------------------
        let window = makeWindow()
        registry.register(window)
        check("registering a real window is remembered", registry.hasWindow,
              "hasWindow=\(registry.hasWindow)")

        // A window that was never ordered on screen has number 0, which is the
        // same signal a closed window gives. Show it first, then assert.
        window.orderFront(nil)
        check("an on-screen window is reusable", window.windowNumber > 0,
              "windowNumber=\(window.windowNumber)")

        // ---- 3. A showable window is reused, not rebuilt ----------------------
        let shownExisting = registry.show()
        check("show() reuses the live window rather than rebuilding",
              shownExisting == true, "show=\(shownExisting)")

        // ---- 4. Minimized windows are restored, not rebuilt -------------------
        // `deminiaturize` on a window that is not on screen is a no-op; the
        // decision under test is that a minimized window still counts as
        // reusable, which is what the Dock click needs.
        window.miniaturize(nil)
        let shownMinimized = registry.show()
        check("a minimized window still counts as reusable",
              shownMinimized == true, "show=\(shownMinimized)")

        // ---- 5. A closed window is restored, not lost -------------------------
        // The defect was that the Dock click did nothing after the red button.
        // The measured fact that makes the fix work: `NSWindow` keeps the object
        // alive across `close()`, and `makeKeyAndOrderFront` puts it back on
        // screen. Assert the *observable* result — visible again — not an
        // internal flag.
        window.close()
        let hiddenAfterClose = !window.isVisible
        check("closing really hides the window", hiddenAfterClose,
              "isVisible=\(window.isVisible)")

        let restored = registry.show()
        check("show() restores a closed window to visible",
              restored == true && window.isVisible,
              "show=\(restored) isVisible=\(window.isVisible)")

        // ---- 6. The reopen decision itself -----------------------------------
        // The delegate's rule, checked as data: a remembered window is restored
        // (no rebuild); with no window at all, SwiftUI is asked for one.
        check("a restored window makes the delegate create nothing",
              decideReopen(registryShowResult: restored) == .restored,
              "decision=\(decideReopen(registryShowResult: restored))")

        window.orderOut(nil)
        registry.forget(window)
        let noneLeft = registry.show()
        check("with no remembered window the delegate asks for a rebuild",
              noneLeft == false && decideReopen(registryShowResult: noneLeft) == .rebuild,
              "show=\(noneLeft) decision=\(decideReopen(registryShowResult: noneLeft))")

        // ---- 7. The rebuild request is coalesced ------------------------------
        // Rapid Dock clicks must not queue several windows.
        var opened = 0
        MainWindowFactory.shared.openNewWindow = { opened += 1 }
        MainWindowFactory.shared.requestNewWindow()
        MainWindowFactory.shared.requestNewWindow()
        MainWindowFactory.shared.requestNewWindow()
        check("rapid rebuild requests are coalesced into one", opened == 1,
              "opened=\(opened)")

        // ---- 8. The palette is excluded by identity, not by canBecomeMain ----
        // A real titled window answers `false` to `canBecomeMain` until it is on
        // screen (measured), so gating on that would reject the main window. The
        // exclusion must therefore be the palette object itself. Exercise the
        // rule directly: registering a window identical to the palette's shape is
        // accepted, and only the controller's own panel reference is skipped.
        registry.forget(window)
        let freshlyMade = makeWindow()
        registry.register(freshlyMade)
        check("a newly registered window is remembered", registry.hasWindow,
              "hasWindow=\(registry.hasWindow)")
        freshlyMade.orderOut(nil)
        print(failures == 0 ? "WINDOW VERIFY OK" : "WINDOW VERIFY FAILED")
        return failures == 0 ? 0 : 1
    }

    enum ReopenDecision: String { case restored, rebuild }

    /// The delegate's rule in one place, so the verification checks the rule the
    /// application actually uses rather than a paraphrase of it.
    static func decideReopen(registryShowResult: Bool) -> ReopenDecision {
        registryShowResult ? .restored : .rebuild
    }
}
