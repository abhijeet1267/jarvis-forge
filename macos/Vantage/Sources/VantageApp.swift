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
        // Window-lifecycle verification. Also exits before any window or backend
        // starts; it builds real NSWindows off-screen and never takes focus.
        if arguments.contains("--verify-window") {
            exit(WindowVerification.run())
        }
        // Navigation-restoration verification. Drives the real history and the
        // real saved-destination store; exits before any window or backend.
        if arguments.contains("--verify-navigation") {
            exit(NavigationVerification.run())
        }
    }

    var body: some Scene {
        WindowGroup(id: MainWindowScene.id) {
            ContentView()
                // 880, not 800: the Devices page's own minimums are the app
                // sidebar's 200 + its list's 300 + its detail's 380, so a 800
                // window floor makes SwiftUI compress the sidebar below its
                // declared floor and clip its leading edge. Measured on screen
                // at 860 (clipped) and 880 (clean).
                .frame(minWidth: 880, minHeight: 520)
                // Report the hosting NSWindow to `MainWindowRegistry` so a Dock
                // click can bring the same window back after it is closed. Zero
                // size, no interaction: it only names the window.
                .background(MainWindowReader().frame(width: 0, height: 0))
                // Install the scene's own window opener once, so the one rebuild
                // path (`MainWindowFactory`) can reach `openWindow(id:)`. It is
                // only available inside a scene body, so this is the one place
                // it can be captured.
                .background(WindowOpenerInstaller())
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
                Button("Show Main Window") {
                    MainWindowRegistry.shared.show()
                }
                .keyboardShortcut("0", modifiers: [.command])
                .help("Bring the main window forward, restoring it if it was closed or minimized.")
                Divider()
                Button("Connect") {
                    Task { await backend.connect(intent: .explicitReconnect) }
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
        DesktopBotController.shared.start()
        WakeWordService.shared.startIfPreviouslyEnabled()
        installMenuBarItem()
        installServicesProvider()
        installTerminationSignals()
        installWakeObserver()
    }

    /// Register the Services menu provider so a passage selected in any app can
    /// be handed to Vantage for a transform.
    ///
    /// This is the explicit capture path V36 requires — the user chooses the
    /// menu item on a selection, so nothing is read until they do. The messages
    /// and menu titles are declared in the bundle's `NSServices`; this is the
    /// object that answers them.
    private func installServicesProvider() {
        NSApp.servicesProvider = self
        NSUpdateDynamicServices()
    }

    /// The Services menu sends one of these per action. `NSPasteboard` holds the
    /// selected text the menu action carried; an empty pasteboard means the app
    /// sent nothing, which the controller reports rather than transforming "".
    @objc func transformSelection(_ pboard: NSPasteboard, userData: String,
                                  error: AutoreleasingUnsafeMutablePointer<NSString>) {
        let text = pboard.string(forType: .string) ?? ""
        let action = AnywhereController.serviceAction(from: userData)
        AnywhereController.shared.transformCaptured(text, action: action)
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
                WakeWordService.shared.stop()
                DesktopBotController.shared.stop()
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
        menu.addItem(withTitle: "Summon Floating Bot (Voice)",
                     action: #selector(summonDesktopBotVoice), keyEquivalent: "")
        menu.addItem(withTitle: "Show / Hide Desktop Floating Bot",
                     action: #selector(toggleDesktopBot), keyEquivalent: "")
        menu.addItem(withTitle: "Toggle \"Hey Vantage\" Wake Word",
                     action: #selector(toggleWakeWord), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Vantage Anywhere…  \u{2325}\u{2423}",
                     action: #selector(openAnywhere), keyEquivalent: "")
        menu.addItem(withTitle: "Open Vantage Studio", action: #selector(openMainWindow),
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

    @objc private func summonDesktopBotVoice() { DesktopBotController.shared.summonByVoice() }
    @objc private func toggleDesktopBot() { DesktopBotController.shared.toggleVisibility() }
    @objc private func toggleWakeWord() { WakeWordService.shared.toggle() }
    @objc private func openAnywhere() { AnywhereController.shared.show() }
    @objc private func openMainWindow() { AnywhereController.shared.openMainWindow() }

    /// A Dock click, or `open -a`, on an app whose windows are all closed.
    ///
    /// This used to `return false` unconditionally and route through
    /// `AnywhereController.openMainWindow()`, whose fallback is
    /// `NSApp.sendAction(newWindowForTab:)`. That selector is a tab-bar
    /// command, not a window factory, so it created nothing: closing the window
    /// and clicking the Dock icon left Vantage running with no interface, and
    /// only a quit-and-relaunch brought it back. Measured against the source.
    ///
    /// The behaviour now:
    ///   * a remembered main window (closed or minimized) is shown again, so the
    ///     scene — and every piece of state inside it — is the same one;
    ///   * only when no window exists at all does this return `true`, which is
    ///     the signal for SwiftUI to create one through the `WindowGroup`.
    ///
    /// Returning `true` with a live window would make AppKit ask SwiftUI for a
    /// second window; returning `false` after showing one would let AppKit
    /// create one anyway. Each branch answers exactly one question.
    func applicationShouldHandleReopen(_ sender: NSApplication,
                                       hasVisibleWindows flag: Bool) -> Bool {
        // A minimized window is not "visible" to AppKit, and it is exactly the
        // case a Dock click must restore, so check the registry rather than the
        // flag alone.
        if MainWindowRegistry.shared.show() {
            return false        // a window was restored; do not ask for another
        }
        // No window of ours exists. Let SwiftUI rebuild it from the scene.
        return true
    }

    /// Closing the last window must NOT quit. Vantage is a service monitor with
    /// a backend to keep alive and a menu bar item, and the person closes the
    /// window to get it out of the way, not to stop the backend. This is the
    /// AppKit default, stated explicitly so a future change to the scene type
    /// cannot silently reverse it.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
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
        WakeWordService.shared.stop()
        DesktopBotController.shared.stop()
        AnywhereController.shared.stop()
        if let statusItem {
            NSStatusBar.system.removeStatusItem(statusItem)
            self.statusItem = nil
        }
        BackendManager.shared.shutdown()
    }
}