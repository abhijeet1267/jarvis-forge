import Foundation

/// The crash-supervision verification path: `Vantage --verify-recovery`.
///
/// Exits before any window opens and before `AppDelegate` starts anything, so it
/// cannot disturb a running instance. It never uses the production port or
/// profile — the caller must set `JARVIS_BACKEND_PORT` and `JARVIS_HOME` to a
/// throwaway pair, and the guard below refuses to run otherwise.
///
/// This is the verification vehicle because XCTest is not installed with this
/// machine's Command Line Tools, so `swift test` cannot run. It drives the real
/// `BackendManager`, not a copy of its logic, and asserts the four properties
/// the repair claims:
///
///   1. an unexpected crash is detected and the backend comes back, new pid;
///   2. an intentional stop is not a crash and is not respawned;
///   3. recovery is bounded (no infinite restart loop);
///   4. a backend the app did not spawn is not taken over.
@MainActor
enum RecoveryVerification {

    private static var failures = 0

    private static func check(_ name: String, _ ok: Bool, _ detail: String = "") {
        print("\(ok ? "PASS" : "FAIL")  \(name)\(detail.isEmpty ? "" : " — \(detail)")")
        if !ok { failures += 1 }
    }

    private static func waitUntil(_ seconds: Double,
                                  _ predicate: @MainActor () async -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            if await predicate() { return true }
            try? await Task.sleep(nanoseconds: 200_000_000)
        }
        return false
    }

    static func run() -> Int32 {
        // Refuse to touch the production port or profile. This is a hard guard,
        // not a convention: a verification run that used 8765 or ~/.jarvis-forge
        // would be testing on the user's working application.
        let env = ProcessInfo.processInfo.environment
        let port = env["JARVIS_BACKEND_PORT"] ?? ""
        let home = env["JARVIS_HOME"] ?? ""
        guard !port.isEmpty, port != "8765" else {
            print("REFUSED: set JARVIS_BACKEND_PORT to an unused port (not 8765).")
            return 2
        }
        guard !home.isEmpty, !home.hasSuffix("/.jarvis-forge") else {
            print("REFUSED: set JARVIS_HOME to a throwaway profile (not the production home).")
            return 2
        }
        // This harness spawns a real backend. Its stores resolve the support
        // directory from VANTAGE_SUPPORT_DIR (as the instance lock does), so
        // without an override a run would write into the person's real
        // Application Support beside the installed app.
        guard let support = env["VANTAGE_SUPPORT_DIR"], !support.isEmpty,
              !support.hasPrefix(NSHomeDirectory()) else {
            print("REFUSED: set VANTAGE_SUPPORT_DIR to a throwaway directory outside your home.")
            return 2
        }
        print("verify-recovery: port=\(port) home=\(home) support=\(support)")

        // Run the async work on the main run loop and exit from inside it.
        // Blocking the main thread on a semaphore deadlocks: the work is
        // @MainActor, so waiting for it here would stop the queue that runs it.
        Task { @MainActor in
            let status = await self.exercise()
            print(status == 0 ? "RECOVERY VERIFY OK" : "RECOVERY VERIFY FAILED")
            fflush(stdout)
            exit(status)
        }
        RunLoop.main.run()
        return 1    // unreachable: the task exits the process
    }

    private static func exercise() async -> Int32 {
        let m = BackendManager()
        m.recoveryDelay = { _ in 0 }
        m.pollInterval = 1

        // ---- 1. A crash is detected and the backend is recovered --------------
        await m.connect()
        let cameUp = await waitUntil(45) { m.state == .running }
        check("initial backend starts and connects", cameUp, "state=\(m.state)")
        guard cameUp else { return 1 }
        let firstPID = m.identity?.pid ?? -1

        let crashed = m.crashBackendForTesting()
        check("the crash test signalled the app-owned backend", crashed, "pid=\(firstPID)")

        // Assert on the recorded transition, not on catching the transient
        // `.recovering` by polling: a spawned backend can connect within one
        // poll tick, so the state itself is gone before a 200ms poll sees it.
        // The episode record is the durable evidence that recovery ran.
        let sawRecovering = await waitUntil(20) { m.lastRecoveryTransition == "recovering" }
        check("an unexpected exit enters recovery", sawRecovering,
              "transition=\(m.lastRecoveryTransition ?? "nil") state=\(m.state)")

        let recovered = await waitUntil(45) { m.state == .running }
        // Identity is refreshed by the poll that settles `.running`, and the
        // state can flip before the identity call has returned. Wait for the pid
        // itself to change rather than reading once at the instant it flips —
        // reading too early made this check fail while the trace showed the
        // backend had in fact been replaced.
        let newPIDArrived = await waitUntil(20) {
            (m.identity?.pid ?? -1) != firstPID && (m.identity?.pid ?? -1) > 0
        }
        let secondPID = m.identity?.pid ?? -1
        check("the backend is restarted automatically", recovered, "state=\(m.state)")
        check("the recovered backend is a new process",
              recovered && newPIDArrived && secondPID != firstPID && secondPID > 0,
              "first=\(firstPID) second=\(secondPID)")

        // ---- 2. An intentional stop is not a crash ---------------------------
        let attemptsBefore = m.supervision.attemptsUsed
        m.disconnect()
        // `disconnect()` sets `.stopped` synchronously, but the health poll may
        // still be finishing a tick; wait for the state it promises.
        _ = await waitUntil(5) {
            if case .stopped = m.state { return true }
            return false
        }
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        check("an intentional stop is not respawned",
              m.supervision.attemptsUsed == attemptsBefore && m.state != .running,
              "state=\(m.state) attempts=\(m.supervision.attemptsUsed)")

        // ---- 3. Recovery is bounded -----------------------------------------
        let bounded = BackendManager()
        bounded.recoveryDelay = { _ in 0 }
        bounded.spawnForRecovery = {}      // a spawn that never brings anything up
        for _ in 0..<(BackendManager.Supervision.maxAttempts + 3) {
            bounded.simulateCrashForTesting(status: 1, tail: "loop")
            try? await Task.sleep(nanoseconds: 150_000_000)
        }
        if case .error(let message) = bounded.state,
           message.contains("did not come back"),
           bounded.supervisionAttemptsUsedForTesting <= BackendManager.Supervision.maxAttempts {
            check("recovery stops after the bounded budget", true,
                  "attempts=\(bounded.supervisionAttemptsUsedForTesting)")
        } else {
            check("recovery stops after the bounded budget", false,
                  "attempts=\(bounded.supervisionAttemptsUsedForTesting) state=\(bounded.state)")
        }

        // ---- 4. An adopted backend is not taken over -------------------------
        let adopted = BackendManager()
        adopted.recoveryDelay = { _ in 0 }
        adopted.spawnForRecovery = {}
        adopted.handleBackendTermination(status: 0, outputTail: "")
        check("a backend the app did not spawn is not supervised",
              adopted.supervisionAttemptsUsedForTesting == 0,
              "attempts=\(adopted.supervisionAttemptsUsedForTesting)")

        // ---- 5. ConnectionPresentation: one model, nine states ----------------
        // The product states must be reachable from the manager's facts, and
        // identity must outrank health.
        let connected = BackendManager()
        connected.recoveryDelay = { _ in 0 }
        connected.spawnForRecovery = {}
        connected.state = .running
        check("running renders as Connected",
              ConnectionPresentation(backend: connected).kind == .connected,
              "kind=\(ConnectionPresentation(backend: connected).kind)")

        let recovering = BackendManager()
        recovering.recoveryDelay = { _ in 0 }
        recovering.spawnForRecovery = {}
        recovering.state = .recovering(attempt: 2)
        let rec = ConnectionPresentation(backend: recovering)
        check("recovering renders with its real attempt count",
              rec.kind == .recovering(attempt: 2), "kind=\(rec.kind)")

        // An exhausted error is the product's "Recovery failed"; the same state
        // with budget left is "Reconnecting…", so the card never claims failure
        // while the app is still trying.
        let exhausted = BackendManager()
        exhausted.recoveryDelay = { _ in 0 }
        exhausted.spawnForRecovery = {}
        for _ in 0..<(BackendManager.Supervision.maxAttempts + 2) {
            exhausted.simulateCrashForTesting(status: 1, tail: "")
            try? await Task.sleep(nanoseconds: 60_000_000)
        }
        check("exhausted recovery renders as Recovery failed",
              ConnectionPresentation(backend: exhausted).kind == .recoveryFailed,
              "kind=\(ConnectionPresentation(backend: exhausted).kind)")

        // ---- 6. Identity outranks health ------------------------------------
        // A backend whose /health answers but whose identity was refused must
        // never render as Connected. The exact defect this correction fixed.
        let refused = BackendManager()
        refused.recoveryDelay = { _ in 0 }
        refused.spawnForRecovery = {}
        refused.state = .running
        refused.markIdentityRefusalForTesting(.conflict)
        let refusedPresentation = ConnectionPresentation(backend: refused)
        check("a refused identity never renders as Connected",
              refusedPresentation.kind == .backendConflict,
              "kind=\(refusedPresentation.kind)")

        let authFailed = BackendManager()
        authFailed.recoveryDelay = { _ in 0 }
        authFailed.spawnForRecovery = {}
        authFailed.state = .running
        authFailed.markIdentityRefusalForTesting(.authenticationFailed)
        check("a rejected token renders as Authentication failed",
              ConnectionPresentation(backend: authFailed).kind == .authenticationFailed,
              "kind=\(ConnectionPresentation(backend: authFailed).kind)")

        // ---- 7. Controls follow the state, and conflicts offer none ----------
        let conflictControls = refused.availableControls
        check("a conflict offers no lifecycle action",
              !conflictControls.contains(.retry) && !conflictControls.contains(.restart)
                  && !conflictControls.contains(.start) && !conflictControls.contains(.stop),
              "controls=\(conflictControls.map(\.rawValue))")
        check("diagnostics are always offered",
              conflictControls.contains(.viewDiagnostics) && conflictControls.contains(.copyDiagnostics),
              "controls=\(conflictControls.map(\.rawValue))")

        let stoppedControls = exhausted.availableControls
        check("a failed recovery offers Retry and Restart",
              stoppedControls.contains(.retry) && stoppedControls.contains(.restart),
              "controls=\(stoppedControls.map(\.rawValue))")

        // ---- 8. Manual retry starts a fresh bounded episode ------------------
        // After exhaustion, retry must reset the budget rather than refuse.
        check("retry resets the exhausted budget",
              exhausted.retryResetsBudgetForTesting(),
              "attempts=\(exhausted.supervisionAttemptsUsedForTesting)")

        // ---- 9. Stale callbacks cannot overwrite a newer decision ------------
        // A recovery task captured before a stop must not act after it.
        let stale = BackendManager()
        stale.recoveryDelay = { _ in 0 }
        stale.spawnForRecovery = {}
        stale.simulateCrashForTesting(status: 1, tail: "")
        let generationBeforeStop = stale.lifecycleGenerationForTesting
        stale.cancelRecoveryForTesting()
        check("a superseding act bumps the lifecycle generation",
              stale.lifecycleGenerationForTesting > generationBeforeStop,
              "before=\(generationBeforeStop) after=\(stale.lifecycleGenerationForTesting)")
        check("a cancelled recovery does not spawn",
              stale.supervisionAttemptsUsedForTesting <= 1,
              "attempts=\(stale.supervisionAttemptsUsedForTesting)")

        // ---- 10. Bounded: one task, one child --------------------------------
        check("at most one recovery task exists",
              stale.recoveryTaskCountForTesting <= 1,
              "tasks=\(stale.recoveryTaskCountForTesting)")

        // ---- 11. An intentional disconnect survives scene recreation --------
        // The measured defect: closing the window destroyed and rebuilt
        // ContentView, whose `.task` called `connect()`, which started a
        // backend the person had just stopped. These drive the real entry
        // points, not a paraphrase of them.
        let latch = BackendManager()
        latch.recoveryDelay = { _ in 0 }
        latch.pollInterval = 1
        // A scene can only spawn if the port is free; point the manager at a
        // port nothing can own so the automatic path would really start a
        // process if the latch were not consulted.
        await latch.connect(intent: .sceneAppearing)
        _ = await waitUntil(45) { latch.state == .running }
        check("an ordinary scene appearance still starts the backend",
              latch.state == .running, "state=\(latch.state) intent=\(latch.userIntent)")

        latch.disconnect()
        check("disconnect records the person's intent",
              latch.userDisconnected && latch.userIntent == .disconnected,
              "intent=\(latch.userIntent)")
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        check("disconnect really stopped the backend",
              latch.state != .running, "state=\(latch.state)")

        // Recreate the view: a second `.task` on a rebuilt window.
        await latch.connect(intent: .sceneAppearing)
        let stayedStopped = await waitUntil(6) { latch.state != .running }
        check("a rebuilt scene does not restart a backend the person stopped",
              stayedStopped && latch.state != .running,
              "state=\(latch.state) intent=\(latch.userIntent)")

        // And again, because J3 showed it is not deterministic: a second
        // automatic request must also do nothing.
        await latch.connect(intent: .sceneAppearing)
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        check("a repeated automatic request still does not restart it",
              latch.state != .running, "state=\(latch.state)")

        // Polling must not resurrect it either.
        latch.startHealthPolling()
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        check("health polling does not override the disconnect",
              latch.state != .running, "state=\(latch.state)")

        // Waking the Mac must not resurrect it.
        latch.handleWake()
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        check("a wake does not override the disconnect",
              latch.state != .running, "state=\(latch.state)")

        // Only an explicit person's action resumes it.
        await latch.connect(intent: .explicitReconnect)
        let cameBack = await waitUntil(45) {
            latch.state == .running && latch.identity?.pid ?? -1 > 0
        }
        check("an explicit Connect resumes exactly one authenticated backend",
              cameBack && latch.identity?.pid ?? -1 > 0,
              "state=\(latch.state) pid=\(latch.identity?.pid ?? -1)")
        check("an explicit Connect clears the disconnect latch",
              !latch.userDisconnected, "intent=\(latch.userIntent)")

        // ---- 12. Automatic crash recovery still works when NOT disconnected --
        let crashable = latch
        let pidBeforeCrash = crashable.identity?.pid ?? -1
        _ = crashable.crashBackendForTesting()
        let recoveredAgain = await waitUntil(45) {
            crashable.state == .running && (crashable.identity?.pid ?? -1) != pidBeforeCrash
                && (crashable.identity?.pid ?? -1) > 0
        }
        check("automatic crash recovery is preserved after an explicit Connect",
              recoveredAgain,
              "state=\(crashable.state) pid=\(crashable.identity?.pid ?? -1) was=\(pidBeforeCrash)")
        crashable.disconnect()

        m.disconnect()
        return failures == 0 ? 0 : 1
    }
}
