import SwiftUI

@main
struct VantageApp: App {

    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var backend = BackendManager.shared
    /// Observed so the View menu's Back/Forward items are built against the real
    /// history. Without this the scene never re-evaluates and the items stay
    /// enabled after the stack is empty.
    @StateObject private var history = NavigationHistory.shared
    /// Observed so a change in Settings → Appearance re-renders the window.
    @StateObject private var appearance = VantageAppearance.shared

    /// `--render-approval-cards <dir>` writes PNGs of the approval card and
    /// exits without starting a backend or a window.
    ///
    /// This is a verification path, not a product feature: the card is
    /// module-internal, so the cheapest honest way to look at it is a launch
    /// argument rather than a second build target that would need its own
    /// visibility changes. It exits before `AppDelegate` does anything, so it
    /// cannot disturb a running instance.
    ///
    /// `--print-voice-permissions` does the same for the two macOS privacy
    /// decisions. Reading an authorization status does not prompt and does not
    /// touch the microphone, but a bare `swiftc` probe has no bundle identity,
    /// so only *this* bundle can answer what macOS thinks of *this* bundle.
    init() {
        let arguments = CommandLine.arguments
        if arguments.count >= 3, arguments[1] == "--render-approval-cards" {
            let status = ApprovalCardPreview.render(to: arguments[2])
            exit(status)
        }
        if arguments.contains("--print-voice-permissions") {
            VoicePermissionReporter.run()
        }
        // Crash-supervision verification. Exits before any window or backend
        // starts, and refuses to run against the production port or profile.
        if arguments.contains("--verify-recovery") {
            exit(RecoveryVerification.run())
        }
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .frame(minWidth: 800, minHeight: 520)
                // Aurora is a light interface. Without this the app inherited
                // the system appearance, and on a Mac set to Dark it rendered
                // entirely dark — measured from a real window capture, not
                // inferred: dark surfaces, white text, no porcelain, no gold.
                // The palette still carries dark values, but light is the
                // designed appearance, so it is what the app opens in.
                .preferredColorScheme(appearance.choice.scheme)
        }
        .windowResizability(.contentMinSize)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .appInfo) {
                Button("About Vantage") {
                    NSApp.orderFrontStandardAboutPanel(nil)
                }
            }
            // Back/Forward mirror the toolbar buttons. They live in a command
            // menu rather than as hidden `.keyboardShortcut` modifiers on the
            // buttons so the shortcut works from any screen — including when
            // focus is inside a text field that would otherwise swallow ⌘[.
            // `NavigationCommands` posts notifications that ContentView
            // observes, because a SwiftUI command closure cannot reach a view's
            // private history object directly.
            CommandGroup(after: .sidebar) {
                Button("Back") {
                    NotificationCenter.default.post(name: .vantageGoBack, object: nil)
                }
                .keyboardShortcut("[", modifiers: [.command])
                .disabled(!history.canGoBack)
                Button("Forward") {
                    NotificationCenter.default.post(name: .vantageGoForward, object: nil)
                }
                .keyboardShortcut("]", modifiers: [.command])
                .disabled(!history.canGoForward)
                Divider()
                Button("Search") {
                    NotificationCenter.default.post(name: .vantageOpenSearch, object: nil)
                }
                .keyboardShortcut("k", modifiers: [.command])
            }
            CommandMenu("Backend") {
                Button("Connect") {
                    Task { await backend.connect() }
                }
                .keyboardShortcut("r", modifiers: [.command, .shift])
                Button("Restart Backend…") {
                    Task { await backend.restartBackend() }
                }
                .help("Stop this checkout's backend and start the current build. "
                      + "Refused when the port is not provably Vantage's own.")
                Button("Disconnect") {
                    backend.disconnect()
                }
                Divider()
                Button("Refresh Health") {
                    Task { await backend.refreshHealth() }
                }
                .keyboardShortcut("r", modifiers: [.command])
            }
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {

    /// Never restore a previous session's windows.
    ///
    /// macOS persists per-bundle-id window state, and a stale entry can leave the app
    /// running with *no window at all* — the process is alive, but the SwiftUI scene is
    /// never activated, so `.task` never fires and the app never connects to the
    /// backend. Measured on this machine: the same binary, same bundle, showed zero
    /// windows on launch and a window on the next line of the same A/B, differing only
    /// by `-ApplePersistenceIgnoreState YES`.
    ///
    /// The window is rebuilt from live backend state on every launch anyway (the
    /// sidebar, the metrics and the connection badge are all fetched fresh), so
    /// restoring a remembered frame buys nothing and can cost the user a window that
    /// never appears. Setting the default before AppKit restores state is what makes
    /// this take effect.
    func applicationWillFinishLaunching(_ notification: Notification) {
        // Refuse to be a second instance before any backend work begins. This is
        // the fix for a measured incident: a development build launched with a
        // flag that does not exist started a second GUI whose backend bound :8765
        // and displaced the running app, orphaning its backend. One process must
        // never be able to do that to another.
        //
        // The check is a kernel exclusive lock, not a bundle-id lookup, because a
        // dev binary has no bundle id and is exactly the case that caused it.
        if !InstanceGuard.acquire() {
            InstanceGuard.activateExistingAndExit()
        }

        UserDefaults.standard.register(defaults: [
            "ApplePersistenceIgnoreState": true,
            "NSQuitAlwaysKeepsWindows": false,
        ])

        // Start the backend here as well as from `ContentView.task`.
        //
        // `connect()` is idempotent (it checks the port and never spawns a second
        // backend), so the duplicate trigger is free. It matters because the
        // delegate's own doc comment records a measured case where the SwiftUI
        // scene never activated: with `.task` as the only trigger, that leaves a
        // live process with no backend and no window. Starting here makes the
        // backend independent of whether SwiftUI ever built a view.
        Task { await BackendManager.shared.connect() }
    }





    /// The menu bar companion. Created once, on launch, holding only the window
    /// and palette it already owns — no second app, no helper process.
    private var statusItem: NSStatusItem?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Register the global shortcut and build the menu bar item once. Both are
        // idempotent (`start` guards on its own flag), so a restored session that
        // calls this twice cannot double-register anything.
        AnywhereController.shared.start()
        installMenuBarItem()
        installTerminationSignals()
        installWakeObserver()
    }

    /// Re-check the backend when the Mac wakes.
    ///
    /// The health poll is suspended while the machine sleeps, so without this a
    /// backend that died during sleep could keep reading "Connected" for up to
    /// one poll interval after wake. The observer only asks for a check; it
    /// never spawns, and supervision remains the only thing that restarts a
    /// crashed backend.
    private func installWakeObserver() {
        let center = NSWorkspace.shared.notificationCenter
        center.addObserver(forName: NSWorkspace.didWakeNotification,
                           object: nil, queue: .main) { _ in
            Task { @MainActor in BackendManager.shared.handleWake() }
        }
    }

    /// Tear down on SIGTERM and SIGINT as well as on a normal Quit.
    ///
    /// `applicationWillTerminate` only runs for AppKit's own quit path. Measured:
    /// `kill -TERM` left the app running *and* its backend orphaned on the port,
    /// because nothing caught the signal. A service that spawns a child has to
    /// stop it on every exit route, not just the polite one.
    ///
    /// The handler runs the same teardown, then exits — doing it on the signal
    /// itself rather than dispatching to the main queue, because a second signal
    /// while waiting would kill the process with the child still alive.
    private func installTerminationSignals() {
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)          // stop the default "die now" behaviour
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler {
                BackendManager.shared.shutdown()
                AnywhereController.shared.stop()
                exit(0)
            }
            source.resume()
            terminationSources.append(source)   // keep alive: a released source stops firing
        }
    }

    /// A lightweight menu bar entry: the palette is reachable even if the
    /// shortcut is taken by another app, which is the honest fallback the brief
    /// asks for.
    private func installMenuBarItem() {
        guard statusItem == nil else { return }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = NSImage(systemSymbolName: "sparkle",
                                     accessibilityDescription: "Vantage")
        item.button?.image?.isTemplate = true
        let menu = NSMenu()
        menu.addItem(withTitle: "Vantage Anywhere…  \u{2325}\u{2423}",
                     action: #selector(openAnywhere), keyEquivalent: "")
        menu.addItem(withTitle: "Open Vantage", action: #selector(openMainWindow),
                     keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Recent commands", action: nil, keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Vantage", action: #selector(quit), keyEquivalent: "q")
        for menuItem in menu.items where menuItem.action != nil {
            menuItem.target = self
        }
        // Fill "Recent commands" from the palette's own store so the menu and the
        // palette never disagree about what was run.
        let recentIndex = menu.items.firstIndex { $0.title == "Recent commands" }
        if let recentIndex, !AnywhereController.shared.recent.isEmpty {
            let submenu = NSMenu()
            for text in AnywhereController.shared.recent.prefix(6) {
                let entry = NSMenuItem(title: text, action: #selector(runRecent(_:)),
                                       keyEquivalent: "")
                entry.target = self
                entry.representedObject = text
                submenu.addItem(entry)
            }
            menu.items[recentIndex].submenu = submenu
        } else if let recentIndex {
            menu.items[recentIndex].isEnabled = false
        }
        item.menu = menu
        statusItem = item
    }

    @objc private func openAnywhere() { AnywhereController.shared.show() }
    @objc private func openMainWindow() { AnywhereController.shared.openMainWindow() }

    /// Bring a main window forward, rebuilding one through SwiftUI if none exists.
    ///
    /// `openMainWindow` already owns the rebuild path (`newWindowForTab:` when no
    /// window remains), so this is the same route the menu bar takes rather than a
    /// second way to make a window.
    fileprivate func revealMainWindow() {
        AnywhereController.shared.openMainWindow()
    }

    /// A dock click, or `open -a`, on an app whose windows are all closed. Returning
    /// false stops AppKit from creating an empty window of its own; the reveal below
    /// is what actually puts the real UI back.
    func applicationShouldHandleReopen(_ sender: NSApplication,
                                       hasVisibleWindows flag: Bool) -> Bool {
        if !flag { revealMainWindow() }
        return false
    }


    @objc private func runRecent(_ sender: NSMenuItem) {
        guard let text = sender.representedObject as? String else { return }
        AnywhereController.shared.show()
        NotificationCenter.default.post(name: .anywhereAskConversation,
                                        object: nil, userInfo: ["prefill": text])
    }

    @objc private func quit() { NSApp.terminate(nil) }

    /// Held so the signal sources stay alive for the process's lifetime.
    private var terminationSources: [DispatchSourceSignal] = []

    func applicationWillTerminate(_ notification: Notification) {
        // Release the Carbon hotkey and its handler before the process goes away,
        // so a relaunch cannot inherit a registration the old process still owns.
        AnywhereController.shared.stop()
        if let statusItem {
            NSStatusBar.system.removeStatusItem(statusItem)
            self.statusItem = nil
        }
        BackendManager.shared.shutdown()
    }
}