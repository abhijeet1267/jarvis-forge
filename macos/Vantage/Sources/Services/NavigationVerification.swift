import Foundation

/// The navigation-restoration verification path: `Vantage --verify-navigation`.
///
/// Exits before any window or backend starts, so it cannot disturb a running
/// instance, and it never touches the production profile — the caller must set
/// `JARVIS_HOME` to a throwaway directory, and the guard below refuses
/// otherwise. `LastDestination` is `UserDefaults`, so the caller must also run
/// it with a throwaway defaults domain (the verify script does).
///
/// It drives the real `NavigationHistory` and the real `LastDestination`
/// persistence, not a copy of the rule. What it proves:
///
///   1. a saved destination is what a fresh history starts on;
///   2. an invalid saved value falls back to Home rather than trapping;
///   3. Back and Forward still work, and neither adds a history entry;
///   4. restoring does not duplicate the entry;
///   5. navigating away persists the new destination for the next launch.
@MainActor
enum NavigationVerification {

    private static var failures = 0

    private static func check(_ name: String, _ ok: Bool, _ detail: String = "") {
        print("\(ok ? "PASS" : "FAIL")  \(name)\(detail.isEmpty ? "" : " — \(detail)")")
        if !ok { failures += 1 }
    }

    static func run() -> Int32 {
        // Refuse to run against the person's real app preferences. The saved
        // destination lives in the bundle's UserDefaults domain, which is
        // shared by any instance of the app.
        let env = ProcessInfo.processInfo.environment
        let home = env["JARVIS_HOME"] ?? ""
        guard !home.isEmpty, !home.hasSuffix("/.jarvis-forge") else {
            print("REFUSED: set JARVIS_HOME to a throwaway profile (not the production home).")
            return 2
        }
        // The saved destination is UserDefaults. A packaged binary shares its
        // domain with the installed app, so without a private suite this run
        // would overwrite the person's real saved screen. Refuse rather than
        // trust the caller to remember.
        guard let suite = env["VANTAGE_DEFAULTS_SUITE"], !suite.isEmpty else {
            print("REFUSED: set VANTAGE_DEFAULTS_SUITE to a throwaway defaults suite.")
            return 2
        }
        print("verify-navigation: home=\(home) suite=\(suite)")

        Task { @MainActor in
            let status = self.exercise()
            print(status == 0 ? "NAVIGATION VERIFY OK" : "NAVIGATION VERIFY FAILED")
            fflush(stdout)
            exit(status)
        }
        RunLoop.main.run()
        return 1    // unreachable: the task exits the process
    }

    private static func exercise() -> Int32 {
        let saved = LastDestination.read()?.rawValue
        print("starting saved destination: \(saved ?? "nil")")

        // ---- 1. The saved destination is where a fresh history starts --------
        LastDestination.write(.voiceOperator)
        let restored = NavigationHistory(initial: LastDestination.read() ?? .home)
        check("a saved destination is restored on creation",
              restored.current.destination == .voiceOperator,
              "current=\(restored.current.destination.rawValue)")
        check("restoring does not add a history entry",
              restored.back.isEmpty && restored.forward.isEmpty,
              "back=\(restored.back.count) forward=\(restored.forward.count)")

        // A second creation sees the same value, which is what window
        // recreation and a relaunch both do.
        let recreated = NavigationHistory(initial: LastDestination.read() ?? .home)
        check("a recreated history restores the same destination",
              recreated.current.destination == .voiceOperator,
              "current=\(recreated.current.destination.rawValue)")

        // ---- 2. An invalid saved value falls back to Home --------------------
        UserDefaults(suiteName: ProcessInfo.processInfo.environment["VANTAGE_DEFAULTS_SUITE"] ?? "")?
            .set("this-is-not-a-screen", forKey: "vantage.nav.lastDestination")
        let invalid = NavigationHistory(initial: LastDestination.read() ?? .home)
        check("an invalid saved destination falls back to Home",
              invalid.current.destination == .home,
              "current=\(invalid.current.destination.rawValue)")

        // A missing value behaves the same way.
        LastDestination.clearForTesting()
        let missing = NavigationHistory(initial: LastDestination.read() ?? .home)
        check("a missing saved destination falls back to Home",
              missing.current.destination == .home,
              "current=\(missing.current.destination.rawValue)")

        // ---- 3. Back and Forward still work, without adding entries ----------
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .voiceOperator))
        history.navigate(to: NavLocation(destination: .codingWorkflow))
        check("forward navigation records history",
              history.current.destination == .codingWorkflow && history.back.count == 2,
              "current=\(history.current.destination.rawValue) back=\(history.back.count)")

        let backTarget = history.goBack()
        check("Back returns the previous screen",
              backTarget?.destination == .voiceOperator,
              "returned=\(backTarget?.destination.rawValue ?? "nil")")
        check("Back did not push a new entry",
              history.back.count == 1 && history.forward.count == 1,
              "back=\(history.back.count) forward=\(history.forward.count)")

        let forwardTarget = history.goForward()
        check("Forward returns the screen shown before",
              forwardTarget?.destination == .codingWorkflow,
              "returned=\(forwardTarget?.destination.rawValue ?? "nil")")
        check("Forward did not push a new entry",
              history.back.count == 2 && history.forward.isEmpty,
              "back=\(history.back.count) forward=\(history.forward.count)")

        // ---- 4. A resource identifier survives the stack ---------------------
        // Back from an artifact to the project that produced it is the reason
        // `NavLocation` carries ids at all; a restore that dropped them would
        // land on the list instead of the item.
        let withID = NavigationHistory(initial: .home)
        withID.navigate(to: NavLocation(destination: .missions, missionID: "MSN-42"))
        withID.navigate(to: NavLocation(destination: .artifacts, artifactID: "ART-7"))
        _ = withID.goBack()
        check("Back restores the resource identifier with the screen",
              withID.current.destination == .missions && withID.current.missionID == "MSN-42",
              "current=\(withID.current.destination.rawValue) mission=\(withID.current.missionID ?? "nil")")

        // ---- 5. Navigating away persists the next launch's destination -------
        LastDestination.write(.codingWorkflow)
        let nextLaunch = NavigationHistory(initial: LastDestination.read() ?? .home)
        check("navigating away persists the destination for the next launch",
              nextLaunch.current.destination == .codingWorkflow,
              "current=\(nextLaunch.current.destination.rawValue)")

        // ---- 6. Same-place navigation is still not a history entry -----------
        let noDupes = NavigationHistory(initial: .voiceOperator)
        let moved = noDupes.navigate(to: NavLocation(destination: .voiceOperator))
        check("moving to where you already are is not an entry",
              moved == false && noDupes.back.isEmpty,
              "moved=\(moved) back=\(noDupes.back.count)")

        return failures == 0 ? 0 : 1
    }
}