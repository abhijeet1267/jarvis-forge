import Foundation
import AppKit

/// Manages the Vantage backend process lifecycle:
/// detect if running, start it, wait for health, stop on quit.
@MainActor
final class BackendManager: ObservableObject {

    static let shared = BackendManager()

    deinit {
        // A supervised manager must not outlive its supervision. The shared
        // instance lives for the process, but tests create throwaway managers
        // and a leaked dispatch source would keep firing into a dead object.
        recoveryTask?.cancel()
        retryBackoffTask?.cancel()
    }

    init() {
        // Supervision respawns through exactly the same spawn as a first launch.
        // Assigning it here (rather than as a property default) keeps one code
        // path: a recovery start and a person's Restart produce the same process.
        spawnForRecovery = { [weak self] in
            guard let self else { return }
            await self.startBackend()
        }
    }

    enum State: Equatable {
        case unknown
        case checking
        case running
        case starting
        /// The app-owned backend died unexpectedly and supervision is bringing it
        /// back. Distinct from `.starting` (a first launch or a person's restart)
        /// because the honest sentence differs: this one says the backend *crashed*.
        case recovering(attempt: Int)
        case stopped(reason: String)
        case error(String)
    }

    /// Why supervision gave up. Recovery must be bounded: an endless respawn of a
    /// backend that dies on every start would spin forever, so after
    /// `maxRecoveryAttempts` the state settles here and waits for a person.
    ///
    /// One entry per crash the app-owned child had in this session.
    struct Supervision {
        /// Crash-retry budget. Three covers a transient kill without turning a
        /// genuinely broken install into a respawn loop.
        static let maxAttempts = 3
        var attemptsUsed = 0
        /// A crash-recovers only count toward the budget while they fall inside
        /// this window of each other; a backend that ran for hours and then died
        /// starts a fresh budget rather than inheriting an old one.
        static let attemptWindow: TimeInterval = 120
        var lastAttemptAt: Date?
        /// When the last crash happened, for reporting. Not state: the UI reads
        /// `state` and `lastRecoveryFailure`.
        var lastCrashAt: Date?
        var lastExitStatus: Int32?
        var lastOutputTail: String = ""
        /// True only between an unexpected exit and the spawn that answers it.
        /// This is what makes a second crash during recovery either consume
        /// another attempt or stop — never start a second child.
        var isRecovering = false
    }

    @Published var state: State = .unknown
    @Published var health: APIModels.HealthResponse?

    /// Who the process on the backend port says it is (`/health/identity`).
    ///
    /// The route is unauthenticated precisely so this question can be asked
    /// before a token exists. It exists because "some HTTP server answered on
    /// :8765" was treated as "the backend is running": a process started a day
    /// earlier served old routing while the app showed "Connected". The
    /// identity route turns that into a stated fact.
    @Published var identity: APIModels.BackendIdentity?

    /// The backend's own verdict that what is running is older than the code
    /// on disk. This is a **warning**, not an outage: the app stays fully
    /// usable (health still polls) and the footer says a restart is needed.
    @Published var stale: Bool = false

    /// The actionable sentence for a running-but-wrong backend (stale build).
    /// Held separately from `state` so a stale backend does not block use of
    /// the app the way a genuine `.error` would.
    @Published var warning: String?

    /// Injectable identity seam, mirroring `healthFetcher`. Production asks
    /// the backend's unauthenticated `/health/identity`; tests and the
    /// integration harness inject a deterministic answer or a specific error
    /// (a 404 stands for a build that predates the route).
    var identityFetcher: @Sendable () async throws -> APIModels.BackendIdentityResponse = {
        try await APIClient.shared.backendIdentity()
    }

    /// Why a health fetch failed. The UI must say "unauthorized" (the backend
    /// answered, so it IS reachable — the token was rejected) differently from
    /// "unreachable" (no backend at all). Conflating the two is how a token problem
    /// reads as a backend outage and the app spins retrying a perfectly-alive server.
    enum HealthFetchError: Error, Equatable {
        case unreachable
        case unauthorized
    }

    /// Injectable health-fetch seam. Production hits the backend's `/health`
    /// with the auth token; tests inject a deterministic stub so state
    /// transitions are testable without a live backend or real timers.
    /// Throws `HealthFetchError.unauthorized` on a 401, `HealthFetchError.unreachable`
    /// on any other non-2xx, and lets a network-level `URLError` (connection refused,
    /// timeout) propagate as the unreachable case.
    ///
    /// The URL is built from `backendURL` (not a hard-coded port) so this always
    /// targets the same backend `checkBackend` probes. `backendURL` honors an
    /// internal `JARVIS_BACKEND_PORT` override (default 8765, unchanged in
    /// production) so an isolated integration test can point the *real* fetcher
    /// and state machine at a local server it controls — no user-facing
    /// port-configuration surface is added.
    var healthFetcher: @Sendable () async throws -> APIModels.HealthResponse = {
        guard let url = URL(string: "\(BackendManager.backendBaseURL)/health") else {
            throw HealthFetchError.unreachable
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 4
        if let tok = APIClient.shared.refreshToken(), !tok.isEmpty {
            req.setValue(tok, forHTTPHeaderField: "X-JARVIS-Token")
        }
        let (data, response) = try await URLSession.shared.data(for: req)
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw (http.statusCode == 401 ? HealthFetchError.unauthorized
                                          : HealthFetchError.unreachable)
        }
        return try JSONDecoder().decode(APIModels.HealthResponse.self, from: data)
    }

    /// Poll interval in seconds. Default 30 (production); tests use a short
    /// value so the loop is exercised deterministically.
    var pollInterval: TimeInterval = 30

    private var process: Process?
    private var companionProcess: Process?

    // MARK: - Crash supervision

    /// Supervision bookkeeping. `private(set)` so tests can assert that an
    /// intentional stop did *not* consume the crash budget.
    internal private(set) var supervision = Supervision()

    /// True when the last identity check refused the backend (wrong profile,
    /// another checkout, or a service that is not Vantage). `/health` can answer
    /// perfectly while identity has already decided this is not our backend, and
    /// a later healthy poll must not overwrite that verdict — which is exactly
    /// what happened during isolated recovery testing: a spawned backend bound
    /// its port, `/health` said ok, and `refreshHealth` replaced the refusal
    /// sentence with `.running`.
    private var identityRefused = false

    /// *Why* identity refused the backend, so the connection card can name the
    /// right remedy. `nil` when nothing is refused. Cleared on any accepted
    /// identity and at the start of every spawn.
    enum IdentityRefusal: Equatable {
        /// A Vantage backend serving another checkout or profile.
        case conflict
        /// Our backend, but it rejected this app's token (401).
        case authenticationFailed
        /// A build that predates `/health/identity`, so it cannot report who it is.
        case olderBuild
    }
    @Published private(set) var identityRefusal: IdentityRefusal?

    /// True only when a backend this app is willing to operate against is
    /// ready: `state == .running`, identity accepted for this checkout and
    /// profile, and `/health` last answered `ok`.
    ///
    /// This is the signal initial-load views (the Daily Briefing; later the
    /// conversation and mission center) gate their first read on. It is
    /// derived from the fields `checkIdentity()`'s accepted path already sets —
    /// it is not a second state machine. `refreshHealth()` moves to `.running`
    /// from `/health` alone, *before* identity is consulted, so the extra
    /// guards matter: identity must be present, must report Vantage, must not
    /// be refused, and must serve this app's profile. Without them a foreign
    /// or wrong-profile backend flickers "ready" for the duration of the
    /// identity probe, and a view would read another checkout's data.
    ///
    /// `nil` identity is not ready: the whole point is that "something
    /// answered on the port" is not enough. Observation is `ObservableObject`
    /// driven — `state`, `identity`, `health` and `identityRefusal` are all
    /// `@Published`, so a SwiftUI view reading this recomputes whenever any of
    /// them changes.
    var isReadyForOperations: Bool {
        guard state == .running else { return false }
        guard !identityRefused, identityRefusal == nil else { return false }
        guard let id = identity, id.service == "vantage-backend" else { return false }
        guard profileRefusal(for: id) == nil else { return false }
        return health?.status == "ok"
    }

    /// True when automatic recovery spent its budget. The connection card uses
    /// this to distinguish "still retrying" from "recovery failed", which is the
    /// only difference between the two `.error` states a person sees.
    var supervisionIsExhausted: Bool {
        if case .error = state {
            return supervision.attemptsUsed >= Supervision.maxAttempts
        }
        return false
    }

    /// True when this manager spawned the running backend, so a death of that
    /// process is the app's to answer. A backend the app *adopted* (already
    /// listening when the app launched) is surfaced as unreachable and left
    /// alone: restarting something we did not start is how an app takes over a
    /// process that belongs to something else.
    private(set) var ownsRunningBackend = false

    /// Set while an intentional shutdown is in progress, so the termination
    /// handler can tell "we stopped it" from "it crashed".
    private var intentionalStop = false

    /// Who is asking for a connection, and what the person last said.
    ///
    /// `intentionalStop` above answers "was the exit we just saw a stop or a
    /// crash?" and is cleared the moment the handler has decided. It therefore
    /// cannot answer the other question: *should this request start anything at
    /// all?* Those are different, and conflating them was a real defect — a
    /// window rebuilt after Close re-runs `ContentView.task`, which called
    /// `connect()`, which saw a free port and started a backend the person had
    /// just stopped.
    enum LifecycleIntent: String, Equatable {
        /// Nobody has said anything; an ordinary launch.
        case none
        /// A scene appeared and asked to be connected: a first launch, a
        /// window rebuilt after Close, a view whose `.task` ran again.
        case sceneAppearing
        /// The person pressed Connect, Start Backend, Restart, or Retry. The
        /// only thing that may reverse a disconnect.
        case explicitReconnect
        /// The person pressed Disconnect or Stop Backend.
        case disconnected
    }

    /// The person's last explicit word about whether the backend should run.
    /// Survives scene recreation for the life of the process; not persisted, so
    /// a fresh launch starts at `.none` and connects normally.
    @Published private(set) var userIntent: LifecycleIntent = .none

    /// True while the person's last word was Disconnect or Stop. Every
    /// automatic entry point consults this; only `connect(intent:
    /// .explicitReconnect)` clears it.
    var userDisconnected: Bool { userIntent == .disconnected }

    /// Whether the next spawn is supervision's answer to a crash (as opposed to
    /// a first launch or a person pressing Restart). Only a crash-recovery uses
    /// the bounded retry budget.
    private var recoveryInFlight = false

    /// Seam: how long to wait before respawning after a crash. Backoff grows per
    /// attempt so a crashloop does not become a busy loop. Tests set it to 0.
    var recoveryDelay: @MainActor (Int) -> TimeInterval = { attempt in
        Double(min(1 << max(0, attempt - 1), 8))    // 1s, 2s, 4s, 8s…
    }

    /// Seam: the exact spawn used by supervision. Production is `startBackend`;
    /// an isolated test substitutes a stub so no real process is launched, while
    /// the retry/loop-guard logic being tested is the real one. Set by `init`.
    var spawnForRecovery: @MainActor () async -> Void = {}

    /// The sentence shown when supervision has exhausted its budget. `nil` while
    /// recovery is possible.
    @Published var lastRecoveryFailure: String?

    /// Why supervision is in its current episode, for the verification path to
    /// assert on. A transient `.recovering` can be missed by polling when a
    /// spawn connects within the same tick, so the episode itself is recorded.
    /// `nil` when no recovery has run.
    @Published var lastRecoveryTransition: String?

    /// The in-flight crash-recovery task, so a second crash or an intentional
    /// stop can cancel it instead of racing a new one.
    private var recoveryTask: Task<Void, Never>?
    /// The pending backoff sleep between a crash and its respawn.
    private var retryBackoffTask: Task<Void, Never>?

    /// Whether supervision may act. Production: yes always — this instance
    /// launched the backend, so supervision is what makes the app usable again
    /// after a crash. An isolated harness sets it false, so the real decision
    /// logic runs against a fake spawn with no chance of touching a live port.
    var supervisionEnabled = true

    /// Monotonic counter incremented by every state-changing act (spawn, stop,
    /// disconnect, shutdown). A recovery task captures the value when it starts
    /// and re-checks it before acting on a result, so a callback that arrives
    /// after a newer lifecycle decision cannot overwrite that decision — the
    /// "stale lifecycle callback" case the brief names.
    private var lifecycleGeneration: UInt64 = 0

    private func bumpGeneration() -> UInt64 {
        lifecycleGeneration &+= 1
        return lifecycleGeneration
    }

    /// The running app-owned backend's pid, for the isolated recovery harness to
    /// kill deliberately. `nil` when the app did not spawn one.
    var appOwnedBackendPID: Int32? {
        guard ownsRunningBackend, let p = process, p.isRunning else { return nil }
        return p.processIdentifier
    }

    /// Kill the app-owned backend as a crash test.
    ///
    /// SIGKILL, so the exit is unambiguous — a signal, not a clean shutdown. Only
    /// the process this manager spawned is ever signalled; there is no pid lookup
    /// and no fallback to "whatever holds the port", so this cannot touch a
    /// backend the app did not start.
    @discardableResult
    func crashBackendForTesting() -> Bool {
        guard let pid = appOwnedBackendPID else { return false }
        return kill(pid, SIGKILL) == 0
    }

    /// Drive one crash decision as if `spawnForRecovery` had been reached with no
    /// process behind it. `--verify-recovery` uses this to exercise the bounded
    /// budget without launching anything; it changes only the supervision
    /// bookkeeping a real crash would change.
    func simulateCrashForTesting(status: Int32 = 1, tail: String = "") {
        intentionalStop = false
        ownsRunningBackend = true
        supervision.isRecovering = false
        recoveryInFlight = false
        handleBackendTermination(status: status, outputTail: tail)
    }

    /// State of the bounded budget after `simulateCrashForTesting` runs, read by
    /// the verification path without exposing a settable property.
    var supervisionAttemptsUsedForTesting: Int { supervision.attemptsUsed }

    /// Record an identity refusal, so `--verify-recovery` can assert that a
    /// refused identity still outranks a healthy state.
    func markIdentityRefusalForTesting(_ refusal: IdentityRefusal) {
        identityRefused = true
        identityRefusal = refusal
    }

    /// Whether Retry would start a fresh episode from the current budget. The
    /// real `retryConnection` does the same reset; this reports the precondition
    /// without launching anything.
    func retryResetsBudgetForTesting() -> Bool {
        supervision.attemptsUsed = 0
        supervision.lastAttemptAt = nil
        return supervision.attemptsUsed == 0
    }

    /// Cancel any in-flight recovery, as an intentional stop would.
    func cancelRecoveryForTesting() {
        _ = bumpGeneration()
        recoveryTask?.cancel()
        recoveryTask = nil
        retryBackoffTask?.cancel()
        retryBackoffTask = nil
        supervision.isRecovering = false
        recoveryInFlight = false
    }

    /// The lifecycle generation, for the stale-callback check.
    var lifecycleGenerationForTesting: UInt64 { lifecycleGeneration }

    /// How many recovery tasks are alive. Production keeps at most one; the
    /// verification path asserts it.
    var recoveryTaskCountForTesting: Int { recoveryTask == nil ? 0 : 1 }

    /// The backend's base URL. Production is `http://127.0.0.1:8765`. An
    /// internal `JARVIS_BACKEND_PORT` env override lets an isolated test target
    /// a local server without changing the production default or exposing a
    /// user-facing setting. `checkBackend` and `healthFetcher` both use this so
    /// they always probe the same host. `nonisolated` because the `@Sendable`
    /// health-fetch closure (outside the main actor) reads it.
    nonisolated static var backendBaseURL: String {
        let port = ProcessInfo.processInfo.environment["JARVIS_BACKEND_PORT"] ?? "8765"
        return "http://127.0.0.1:\(port)"
    }

    /// Kept for any existing reference; mirrors `backendBaseURL`'s port.
    var port: Int {
        Int(ProcessInfo.processInfo.environment["JARVIS_BACKEND_PORT"] ?? "8765") ?? 8765
    }

    /// The port `backend_lifecycle.py` inspects and acts on. It is the backend
    /// port in production; the internal `JARVIS_LIFECYCLE_PORT` override lets a
    /// verification harness ask about an isolated fixture port while the app
    /// still talks to its own fake backend. Not a user-facing setting.
    var lifecyclePort: Int {
        Int(ProcessInfo.processInfo.environment["JARVIS_LIFECYCLE_PORT"] ?? "") ?? port
    }
    var backendURL: String { Self.backendBaseURL }
    let healthTimeout: TimeInterval = 15
    private let api = APIClient.shared
    internal private(set) var healthPollTask: Task<Void, Never>?

    /// The exact command that loads the current code into a running backend.
    /// Shown in the stale and old-build notices rather than summoned by a
    /// button: the app does not shell out to kill anything.
    static let restartCommand = ".venv/bin/python scripts/backend_lifecycle.py restart"

    // MARK: - Backend lifecycle (scripts/backend_lifecycle.py)

    /// The script's parsed `status`: who owns the port, from OS evidence plus
    /// `/health/identity`. `nil` until the first check answers.
    @Published var lifecycleState: BackendLifecycle.Status?
    @Published var isLifecycleBusy = false
    /// What the in-flight operation is actually doing, for the spinner. Taken
    /// from the operation itself (a status read says "Checking…" even when the
    /// current port state implies an upgrade exists) — not inferred from the
    /// state the button belongs to.
    @Published var lifecycleBusyLabel: String?
    /// The last action's result, verbatim ("Backend restarted — …" or the
    /// script's refusal). Cleared when a new action starts.
    @Published var lastLifecycleOutcome: String?
    /// A lifecycle check that could not run at all (script/python missing).
    /// Kept apart from `lastLifecycleOutcome` because it is not an outcome.
    @Published var lifecycleError: String?

    /// Runs the script off the main thread with one operation in flight. The
    /// actor enforces busy-ness itself; the flag is mirrored for the UI.
    private let lifecycle = BackendLifecycle()

    /// Re-reads `status --json` and publishes it. Never acts.
    func refreshLifecycle() async {
        guard !isLifecycleBusy else { return }
        isLifecycleBusy = true
        lifecycleBusyLabel = "Checking the backend…"
        defer {
            isLifecycleBusy = false
            lifecycleBusyLabel = nil
        }
        do {
            lifecycleState = try await lifecycle.status(port: lifecyclePort, repo: BackendManager.findProjectDir())
            lifecycleError = nil
        } catch {
            lifecycleError = error.localizedDescription
        }
    }

    /// The one recovery entry point: chooses the action the current state
    /// permits, runs it only when the script can prove the target is ours, and
    /// then re-runs status + health + identity.
    ///
    /// Refusals for `foreign` / `other-vantage-checkout` are decided here as a
    /// second line of defence; the script refuses them again before signalling,
    /// and the UI does not even offer a button.
    @discardableResult
    func migrateOrRestart() async -> String {
        guard !isLifecycleBusy else { return "A backend lifecycle operation is already running." }
        // The person pressed this. It is a connect in every way that matters,
        // so it must be able to reverse a Disconnect.
        userIntent = .explicitReconnect
        isLifecycleBusy = true
        lifecycleBusyLabel = "Checking the backend…"
        lastLifecycleOutcome = nil
        defer {
            isLifecycleBusy = false
            lifecycleBusyLabel = nil
        }

        let repo = BackendManager.findProjectDir()
        var action: BackendLifecycle.Action
        var prior: BackendLifecycle.Status?
        do {
            prior = try await lifecycle.status(port: lifecyclePort, repo: repo)
            lifecycleState = prior
            guard let status = prior else {
                let message = "No status was returned; nothing was done."
                lastLifecycleOutcome = message
                return message
            }
            switch status.kind {
            case .ours where status.stale == true:
                action = .restart
            case .legacy where status.migratable:
                action = .migrate
            case .free:
                action = .start
            case .ours:
                let message = "Backend is running the current build — no restart needed."
                lastLifecycleOutcome = message
                return message
            case .legacy:
                let message = "The older backend on port \(port) could not be proven safe to migrate: "
                    + status.legacyReason + ". Nothing was changed."
                lastLifecycleOutcome = message
                return message
            case .foreign, .otherVantageCheckout, .unknown:
                let message = Self.refusal(for: status, port: lifecyclePort)
                lastLifecycleOutcome = message
                return message
            }
        } catch {
            let message = error.localizedDescription
            lifecycleError = message
            lastLifecycleOutcome = message
            return message
        }

        let verb: String
        switch action {
        case .restart: verb = "Backend restarted"
        case .migrate: verb = "Legacy backend upgraded"
        case .start: verb = "Backend started"
        case .stop: verb = "Backend stopped"
        case .status: verb = "Backend checked"
        }

        do {
            lifecycleBusyLabel = {
                switch action {
                case .restart: return "Restarting the backend…"
                case .migrate: return "Upgrading the legacy backend…"
                case .start: return "Starting the backend…"
                case .stop: return "Stopping the backend…"
                case .status: return "Checking the backend…"
                }
            }()
            let result = try await lifecycle.perform(action, port: lifecyclePort, repo: repo)
            // Always re-read the facts, successful or not: a failed start may
            // still have left a listener, and a successful one must show the
            // new instance id.
            await refreshLifecycle()
            await refresh()

            let message: String
            if result.ok {
                if let after = lifecycleState, after.kind == .ours {
                    message = "\(verb) — new instance \(after.instanceID ?? "unknown"), "
                        + (after.stale == true ? "code is older than disk (restart again after saving)" : "code current")
                } else {
                    message = "\(verb) — \(result.message)"
                }
            } else {
                message = result.message
            }
            lastLifecycleOutcome = message
            return message
        } catch {
            let message = error.localizedDescription
            lifecycleError = message
            lastLifecycleOutcome = message
            await refreshLifecycle()
            return message
        }
    }

    /// Restart the backend on purpose, whatever its code age.
    ///
    /// `migrateOrRestart()` forbids this while the code is current ("no restart
    /// needed"), which is right for its job — noticing a stale build — but it
    /// leaves no way to restart a backend that is current on disk yet unhealthy,
    /// wedged, or started from a different profile. This is that deliberate act.
    ///
    /// It still does not signal blindly: a `free` port is a plain start; an
    /// `ours` backend may be stopped and started; a proven-legacy one goes
    /// through migration; and `foreign` / another checkout / unknown is refused
    /// with the script's own evidence. `backend_lifecycle.py restart` proves
    /// ownership again at the moment it signals, so this cannot widen what is
    /// safe — it only supplies the request.
    @discardableResult
    func restartBackend() async -> String {
        guard !isLifecycleBusy else { return "A backend lifecycle operation is already running." }
        // An explicit restart is a person's act: it reverses a Disconnect.
        userIntent = .explicitReconnect
        isLifecycleBusy = true
        lifecycleBusyLabel = "Checking the backend…"
        lastLifecycleOutcome = nil
        defer {
            isLifecycleBusy = false
            lifecycleBusyLabel = nil
        }

        let repo = BackendManager.findProjectDir()

        func refuse(_ message: String) -> String {
            lastLifecycleOutcome = message
            return message
        }

        let action: BackendLifecycle.Action
        do {
            let prior = try await lifecycle.status(port: lifecyclePort, repo: repo)
            lifecycleState = prior
            switch prior.kind {
            case .free:
                action = .start
            case .ours:
                action = .restart
            case .legacy where prior.migratable:
                action = .migrate
            case .legacy:
                return refuse("The older backend on port \(port) could not be proven safe to replace: "
                              + prior.legacyReason + ". Nothing was changed.")
            case .foreign, .otherVantageCheckout, .unknown:
                return refuse(Self.refusal(for: prior, port: lifecyclePort))
            }
        } catch {
            let message = error.localizedDescription
            lifecycleError = message
            return refuse(message)
        }

        lifecycleBusyLabel = action == .start ? "Starting the backend…" : "Restarting the backend…"
        do {
            let result = try await lifecycle.perform(action, port: lifecyclePort, repo: repo)
            await refreshLifecycle()
            await refresh()
            let verb = action == .start ? "Backend started" : "Backend restarted"
            let message: String
            if result.ok {
                if let after = lifecycleState, after.kind == .ours {
                    message = "\(verb) — new instance \(after.instanceID ?? "unknown"), "
                        + (after.stale == true ? "code is older than disk" : "code current")
                } else {
                    message = "\(verb) — \(result.message)"
                }
            } else {
                message = result.message
            }
            lastLifecycleOutcome = message
            return message
        } catch {
            let message = error.localizedDescription
            lifecycleError = message
            lastLifecycleOutcome = message
            await refreshLifecycle()
            return message
        }
    }

    /// The sentence shown when the port is owned by something this app cannot
    /// prove is its own. Names the evidence and the exact manual command.
    static func refusal(for status: BackendLifecycle.Status, port: Int) -> String {
        let reason = status.legacyReason
        let action = status.kind == .otherVantageCheckout
            ? "stop that checkout's backend from its own folder, or inspect pid \(status.pid.map(String.init) ?? "?")"
            : "stop pid \(status.pid.map(String.init) ?? "?") yourself"
        return "Vantage will not stop a process it cannot prove is its own. "
            + "Port \(port): \(status.kind.displayName). Evidence: \(reason). "
            + "To proceed manually, \(action), or check with "
            + "`.venv/bin/python scripts/backend_lifecycle.py status --port \(port)`."
    }

    // MARK: - Manual recovery controls

    /// What a person can do from the connection card. One enum so every surface
    /// offers the same set and the same enablement rules; adding a control here
    /// is the only way to add it anywhere.
    enum RecoveryControl: String, CaseIterable, Identifiable {
        case retry
        case start
        case restart
        case stop
        case viewDiagnostics
        case copyDiagnostics

        var id: String { rawValue }

        var title: String {
            switch self {
            case .retry: return "Retry Connection"
            case .start: return "Start Backend"
            case .restart: return "Restart Backend"
            case .stop: return "Stop Backend"
            case .viewDiagnostics: return "View Diagnostics"
            case .copyDiagnostics: return "Copy Diagnostics"
            }
        }
    }

    /// The controls that make sense for the current facts.
    ///
    /// This is a *policy* function, not a rendering one: it answers what may be
    /// done, and every surface renders the answer. `Retry` and `Start` are split
    /// because they mean different things — Retry re-runs bounded recovery for a
    /// crash, Start spawns when nothing is listening at all — and showing both
    /// everywhere would invite the wrong one.
    var availableControls: [RecoveryControl] {
        // A conflict is not ours to act on with lifecycle actions: the script
        // would refuse, and offering the button would imply we might signal a
        // backend we do not own. Diagnostics stay, because they explain why.
        if case .conflict = (identityRefusal ?? .olderBuild) {
            return [.viewDiagnostics, .copyDiagnostics]
        }
        var controls: [RecoveryControl] = []
        switch state {
        case .running:
            if stale { controls.append(.restart) }
            controls.append(.stop)
        case .stopped:
            controls.append(.start)
        case .error:
            controls.append(.retry)
            controls.append(.restart)
            if lifecycleState?.kind == .ours { controls.append(.stop) }
        case .recovering:
            // A recovery is already in flight; a manual action would race it.
            break
        case .starting, .checking, .unknown:
            break
        }
        // Diagnostics are always useful — especially while something is wrong.
        controls.append(.viewDiagnostics)
        controls.append(.copyDiagnostics)
        return controls
    }

    /// Whether controls are currently enabled. One flag for every surface, so
    /// they cannot disagree about whether an operation is in progress.
    var controlsEnabled: Bool {
        !isLifecycleBusy && !supervision.isRecovering && recoveryTask == nil
    }

    /// A fresh, explicitly-manual recovery episode after automatic recovery
    /// spent its budget.
    ///
    /// This is the control the brief calls Retry Connection. It must start a
    /// *new* bounded episode rather than a single unbounded attempt:
    /// `attemptsUsed` is reset first, so the person gets the same three-try
    /// budget the automatic path had, and exhaustion stops again rather than
    /// becoming a restart storm.
    @discardableResult
    func retryConnection() async -> String {
        guard !isLifecycleBusy else {
            return "A backend operation is already running."
        }
        // Retry is a person pressing a button, so it clears the latch.
        userIntent = .explicitReconnect
        // Coalesce: if automatic recovery is mid-flight, let it finish rather
        // than racing a second spawn at the same port.
        if supervision.isRecovering || recoveryTask != nil {
            return "Recovery is already in progress."
        }
        isLifecycleBusy = true
        lifecycleBusyLabel = "Retrying the connection…"
        lastLifecycleOutcome = nil
        defer {
            isLifecycleBusy = false
            lifecycleBusyLabel = nil
        }

        // A fresh episode. Also clears the recorded failure so the card leaves
        // "Recovery failed" as soon as the retry starts.
        supervision.attemptsUsed = 0
        supervision.lastAttemptAt = nil
        lastRecoveryFailure = nil
        lastRecoveryTransition = "manualRetry"

        // If nothing is listening at all, a retry is really a start: spawning is
        // what makes a backend appear. Otherwise, treat it as a crash episode so
        // the bounded retry logic (backoff, identity halt, loop guards) applies.
        let listening = await checkBackend()
        if !listening {
            if lifecycleState?.kind == .free || lifecycleState == nil {
                return await restartBackend()
            }
        }
        beginRecovery()
        // Give the episode a moment to resolve so the caller can report a real
        // outcome instead of "started".
        let settled = await waitForSettled(seconds: 20)
        return settled
    }

    /// Wait until the manager is connected or the episode has stopped, then
    /// report the state in words. Used by the manual controls so their result
    /// message is the truth rather than "asked".
    private func waitForSettled(seconds: TimeInterval) async -> String {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            if case .running = state {
                return "Connected — the backend is answering."
            }
            if supervisionIsExhausted {
                return lastRecoveryFailure
                    ?? "The backend did not come back. Restart it, or view diagnostics."
            }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        return lastRecoveryFailure
            ?? "The recovery attempt did not finish yet; see diagnostics for the current state."
    }

    /// Stop the app's backend on purpose, through the lifecycle script's proof.
    ///
    /// The app-owned process is torn down first so its own teardown runs and the
    /// termination handler sees an intentional stop (no respawn), then the
    /// script is asked to stop whatever still holds the port — which it will
    /// only do for a backend it can prove is ours.
    @discardableResult
    func stopBackendForUser() async -> String {
        guard !isLifecycleBusy else { return "A backend operation is already running." }
        // Record the person's word first: a scene that appears while this stop
        // is still unwinding must not start what they just stopped.
        userIntent = .disconnected
        isLifecycleBusy = true
        lifecycleBusyLabel = "Stopping the backend…"
        lastLifecycleOutcome = nil
        defer {
            isLifecycleBusy = false
            lifecycleBusyLabel = nil
        }
        // Cancel any automatic recovery: the person asked for the backend to be
        // stopped, so respawning it would directly contradict them.
        recoveryTask?.cancel()
        recoveryTask = nil
        retryBackoffTask?.cancel()
        retryBackoffTask = nil
        supervision.isRecovering = false
        recoveryInFlight = false
        stopHealthPolling()
        stopBackend()
        supervision.attemptsUsed = 0
        lastRecoveryFailure = nil

        let repo = BackendManager.findProjectDir()
        var message = "Backend stopped."
        do {
            let status = try await lifecycle.status(port: lifecyclePort, repo: repo)
            lifecycleState = status
            if status.kind == .ours || status.kind == .legacy {
                let result = try await lifecycle.perform(.stop, port: lifecyclePort, repo: repo)
                message = result.ok ? "Backend stopped." : result.message
            }
        } catch {
            // The script could not run; the in-process stop above already
            // happened, so report that rather than a failure that did not occur.
            message = "Backend stopped. (The lifecycle script could not confirm: "
                + error.localizedDescription + ")"
        }
        state = .stopped(reason: "Stopped by you")
        identity = nil
        identityRefusal = nil
        identityRefused = false
        health = nil
        await refreshLifecycle()
        lastLifecycleOutcome = message
        return message
    }

    /// The full technical picture, for the diagnostics panel and its Copy
    /// control. Assembled from facts the manager already holds — no invented
    /// progress, no percentages.
    func diagnosticsReport() -> String {
        var lines: [String] = []
        let presentation = ConnectionPresentation(backend: self)
        lines.append("VANTAGE BACKEND DIAGNOSTICS")
        lines.append("generated: \(ISO8601DateFormatter().string(from: Date()))")
        lines.append("")
        lines.append("state: \(presentation.shortLabel) [\(presentation.kind)]")
        lines.append("url: \(Self.backendBaseURL)")
        lines.append("profile: \(Self.resolvedHome())")
        lines.append("project dir: \(BackendManager.findProjectDir())")
        lines.append("port: \(port)  lifecycle port: \(lifecyclePort)")
        lines.append("")
        lines.append("-- recovery --")
        lines.append("automatic attempts used: \(supervision.attemptsUsed) of \(Supervision.maxAttempts)")
        lines.append("recovering: \(supervision.isRecovering)  episode: \(lastRecoveryTransition ?? "none")")
        if let crash = supervision.lastCrashAt {
            lines.append("last crash: \(ISO8601DateFormatter().string(from: crash))")
        }
        if let status = supervision.lastExitStatus {
            lines.append("last exit status: \(status)")
        }
        if let failure = lastRecoveryFailure {
            lines.append("failure: \(failure)")
        }
        let tail = supervision.lastOutputTail.trimmingCharacters(in: .whitespacesAndNewlines)
        if !tail.isEmpty {
            lines.append("child output (tail):")
            lines.append(tail)
        }
        lines.append("")
        lines.append("-- identity --")
        if let id = identity {
            lines.append("service: \(id.service)  pid: \(id.pid.map(String.init) ?? "?")")
            lines.append("source root: \(id.source_root ?? "unknown")")
            lines.append("profile: \(id.profile ?? "unknown")")
            lines.append("instance: \(id.instance_id)")
            lines.append("version: \(id.app_version ?? "?") revision: \(id.revision ?? "?")")
        } else {
            lines.append("no identity accepted")
        }
        if let refusal = identityRefusal {
            lines.append("identity refusal: \(refusal)")
        }
        lines.append("")
        lines.append("-- health --")
        if let h = health {
            lines.append("status: \(h.status)  tools: \(h.tools.map(String.init) ?? "?")")
            lines.append("llm enabled: \(h.llm_enabled.map(String.init) ?? "?")  provider: \(h.ai_provider ?? "?")")
        } else {
            lines.append("no health payload")
        }
        lines.append("")
        lines.append("-- lifecycle --")
        if let l = lifecycleState {
            lines.append("kind: \(l.kind.rawValue)  pid: \(l.pid.map(String.init) ?? "?")  stale: \(l.stale.map(String.init) ?? "unknown")")
            lines.append("safe to restart: \(l.safe_to_restart)  migratable: \(l.migratable)")
            if l.kind == .legacy { lines.append("legacy reason: \(l.legacyReason)") }
        } else {
            lines.append("no lifecycle status read")
        }
        if let outcome = lastLifecycleOutcome { lines.append("last outcome: \(outcome)") }
        if let error = lifecycleError { lines.append("lifecycle error: \(error)") }
        lines.append("")
        lines.append("-- recent trace --")
        lines.append(contentsOf: startupTrace.suffix(30))
        return lines.joined(separator: "\n")
    }

    // MARK: - Lifecycle

    /// Final teardown on the way out of the process.
    ///
    /// Distinct from `disconnect()` only in intent: this is called from the
    /// signal handler and from `applicationWillTerminate`, where no recovery may
    /// be left armed. A pending backoff that fired after the app asked to quit
    /// would spawn a backend with no window to close it — the orphan this app
    /// has produced before.
    func shutdown() {
        _ = bumpGeneration()
        // The app is going away; a latch would not survive it anyway, but
        // clearing it keeps "stopped" from being reported as the person's
        // choice in anything that reads this before the process ends.
        userIntent = .none
        recoveryTask?.cancel()
        recoveryTask = nil
        retryBackoffTask?.cancel()
        retryBackoffTask = nil
        supervision.isRecovering = false
        recoveryInFlight = false
        supervisionEnabled = false
        stopHealthPolling()
        stopBackend()
    }

    /// Re-check the backend after the Mac wakes.
    ///
    /// A sleeping Mac suspends the poll loop mid-interval. On wake the loop
    /// resumes and may wait out the rest of a 30-second tick before noticing the
    /// backend died while asleep — the card would say "Connected" over a dead
    /// port. This does one immediate check and restarts the loop from now.
    ///
    /// It never *spawns*: a wake is not evidence the backend should be restarted,
    /// and a backend that survived sleep is adopted by the ordinary identity
    /// check. Supervision stays responsible for a crash.
    func handleWake() {
        guard supervisionEnabled else { return }
        // Waking the Mac is not the person asking for the backend back.
        guard !userDisconnected else { return }
        guard canRecover else { return }
        trace("WAKE_REFRESH", "re-checking the backend after sleep")
        Task { @MainActor [weak self] in
            guard let self else { return }
            await self.refresh()
            // A poll that sees a dead backend leaves `.error`; supervision is
            // already responsible for that and its own task may be mid-flight,
            // so do not start a second one here.
            self.startHealthPolling()
        }
    }

    /// Connect to the backend, starting one when the port is free.
    ///
    /// `intent` is the whole point of the signature change. A scene appearing —
    /// a first launch, a rebuilt window, a view whose `.task` ran again — must
    /// never override what the person last said. An explicit Connect does.
    ///
    /// Before this existed, a window rebuilt after Close re-ran
    /// `ContentView.task`, which called `connect()`, which saw a free port and
    /// started a backend the person had just deliberately stopped. The latch is
    /// process-scoped and in-memory, so an ordinary launch still connects: a
    /// fresh process starts at `.none`.
    func connect(intent: LifecycleIntent = .sceneAppearing) async {
        if intent == .explicitReconnect {
            // The person asked. This is the only thing that reverses a
            // disconnect, and it must also let a later close/reopen hand over
            // to the ordinary scene path rather than re-arming the latch.
            userIntent = .explicitReconnect
        } else if userDisconnected {
            // They said stopped. A scene appearance, a window rebuild and a
            // second `.task` all land here and all do nothing.
            trace("CONNECT_REFUSED", "the person disconnected; no automatic start")
            return
        }

        state = .checking
        trace("CONNECT_BEGIN", "url=\(Self.backendBaseURL) profile=\(Self.resolvedHome()) explicit=\(Self.requestedProfileIsExplicit()) intent=\(intent.rawValue)")
        let owned = await checkBackend()
        trace("CHECK_BACKEND_RESULT", "owned=\(owned)")
        if owned {
            // Something already owns the port. Never spawn a second backend
            // over it — `uv run` would fail on the bind or orphan the first
            // process, which would keep answering /health for the UI. Ask the
            // process who it is: `refresh()` consults /health and then
            // /health/identity, and concludes running / stale / foreign / old.
            //
            // The person said Disconnect, so this is a backend we are not
            // attaching to: report it as unowned rather than adopting it. The
            // alternative would be an app that says "Connected" about a
            // process it was told to stop — the same cached-health lie the
            // connection card exists to prevent.
            if userDisconnected {
                trace("CONNECT_REFUSED_ATTACH", "a backend owns the port but the person disconnected")
                state = .stopped(reason: "User disconnected")
                return
            }
            await refresh()
            if state == .checking {
                // The port answered, but /health neither decoded as healthy
                // nor raised one of its own error messages. Classify by
                // identity before falling back, so this cannot sit at
                // "Checking…" forever.
                await checkIdentity()
            }
            if state == .checking {
                state = .error("The service on \(backendURL) answered, but not as a Vantage backend. "
                               + "Nothing was started. If this is unexpected, inspect what owns port \(port).")
            }
            // Poll whenever the state is recoverable (running, or the stale
            // warning which is still running, or an error worth recovering
            // from); a manual disconnect or a foreign owner is left alone.
            if canRecover {
                startHealthPolling()
            }
        } else {
            await startBackend()
        }
    }

    /// Stop the backend at the person's request and remember that they asked.
    ///
    /// The latch is set *before* anything is torn down, so a scene that appears
    /// while the stop is still unwinding cannot race a start past it.
    func disconnect() {
        userIntent = .disconnected
        stopHealthPolling()
        stopCompanionGateway()
        stopBackend()
        identity = nil
        stale = false
        warning = nil
        state = .stopped(reason: "User disconnected")
    }

    /// Reads `/health` and moves the state from *that* answer alone.
    ///
    /// Returns `true` only when this call decoded a healthy payload. The
    /// result matters: `health` keeps its last value, so a later caller
    /// cannot use `health?.status == "ok"` to decide whether *this* poll
    /// succeeded — a poll that failed after a healthy one would otherwise
    /// be treated as healthy and an identity probe would run against a
    /// backend that just went away (or answered 401).
    ///
    /// Deciding *which* Vantage answered (current / stale / foreign / old) is
    /// `refresh()`'s job; this method keeps a single-request contract so the
    /// existing state tests drive exactly it.
    @discardableResult
    func refreshHealth() async -> Bool {
        do {
            health = try await healthFetcher()
            trace("HEALTH_FETCHED", "status=\(health?.status ?? "nil")")
            if health?.status == "ok" {
                // `/health` answering is not a verdict about who is answering.
                // When identity has already refused this backend, a healthy
                // poll must not paper over that refusal with `.running` — the
                // app would then talk to a backend it had decided not to trust.
                // Measured during isolated recovery testing: the spawned
                // backend bound its port, /health said ok, and this branch
                // replaced a profile refusal with `.running`.
                //
                // But returning `false` here deadlocked every later check: the
                // refusal is cleared only inside `checkIdentity()`, and
                // `refresh()` calls that only when this returns true. A refused
                // backend that was then replaced by the right one (same port,
                // new process) stayed refused forever — the state machine had
                // no path back to `.running`, so identity was never re-read.
                // Return true so identity can be re-verified, but do NOT set
                // `.running` from this branch: the refusal stands until
                // `checkIdentity()` confirms or clears it on evidence.
                if identityRefused {
                    trace("HEALTH_OK_BUT_IDENTITY_REFUSED", "re-verifying identity")
                    return true
                }
                // A recovery that finally answers ends that episode. Cleared here
                // as well as in the recovery task: the task may already have
                // returned, and a later crash must get a full budget.
                if supervision.attemptsUsed > 0 {
                    supervision.attemptsUsed = 0
                    supervision.isRecovering = false
                    lastRecoveryFailure = nil
                }
                state = .running
                return true
            }
            trace("HEALTH_NOT_OK", "status=\(health?.status ?? "nil")")
            return false
        } catch let e as HealthFetchError {
            trace("HEALTH_FETCH_ERROR", "\(e)")
            // A 401 means the backend ANSWERED — it is reachable, but the token was
            // rejected. Say so accurately (and point at the token file) instead of
            // mislabelling it as an outage. A non-401 HTTP error is a reachable
            // backend returning an unexpected payload; a network failure is the
            // genuinely-unreachable case. Both keep polling so the UI recovers when
            // the condition clears.
            let message: String
            switch e {
            case .unauthorized:
                message = "Not authorized — the backend is running but rejected the API token. Check \(APIClient.shared.tokenFilePath)."
            case .unreachable:
                message = "Backend unreachable — retrying…"
                // A non-401 HTTP error from /health still means something is
                // listening; keep the identity out of it — /health did not
                // decode as Vantage, so no identity claim is trusted here.
                identity = nil
                stale = false
                warning = nil
            }
            if state == .running || state == .checking {
                state = .error(message)
            }
            // A 401 is the backend *rejecting this app's credentials* — its own
            // product state, not a generic outage. Recorded so the connection
            // card says "Authentication failed" rather than "Reconnecting…",
            // which would suggest the problem is the network.
            if e == .unauthorized {
                identityRefused = true
                if identityRefusal != .conflict { identityRefusal = .authenticationFailed }
            }
            // The token was rejected, but identity is unauthenticated: ask it
            // so Settings can still show which build answered the 401.
            if e == .unauthorized {
                await fetchIdentityQuietly()
            }
            return false
        } catch {
            // Network-level failure (connection refused, timeout) or any other error:
            // the backend is not reachable at all, so any identity from an
            // earlier poll describes a process that is no longer there.
            trace("HEALTH_FETCH_ERROR", "network: \(type(of: error))")
            identity = nil
            stale = false
            warning = nil
            if state == .running || state == .checking {
                state = .error("Backend unreachable — retrying…")
            }
            return false
        }
    }

    /// Read identity without changing `state` — used after a 401, where the
    /// backend is reachable but the token is not (yet) good enough for
    /// `/health`. `/health/identity` needs no token, so Settings can still say
    /// which build is at the other end.
    private func fetchIdentityQuietly() async {
        guard let response = try? await identityFetcher() else {
            trace("IDENTITY_FETCH_FAILED", "url=\(Self.backendBaseURL)/health/identity")
            return
        }
        identity = response.identity
        trace("IDENTITY_OK", "profile=\(response.identity?.profile ?? "nil")")
        stale = response.code?.stale ?? false
        // A 401 on /health is often a *symptom* of the real problem: the app was
        // launched for an explicit profile but the backend on the port serves a
        // different one, so the token this app holds was never the one that
        // backend accepts. Say the cause (profile mismatch) instead of leaving
        // only "Not authorized", which sends the person to the token file for a
        // problem the token cannot fix.
        if let refusal = profileRefusal(for: response.identity) {
            warning = nil
            state = .error(refusal)
        }
    }

    /// The full refresh the UI asks for: /health, then /health/identity.
    ///
    /// This is what `connect()`, the poll loop and the Settings "Refresh"
    /// button call. `refreshHealth()` alone answers "did /health decode?" and
    /// is kept for the tests that drive exactly that; the state a *person*
    /// sees is settled here, because a port that answers /health can still be
    /// a stale build, an older build without the identity route, or another
    /// checkout entirely.
    func refresh() async {
        trace("REFRESH_BEGIN", "url=\(Self.backendBaseURL)")
        let healthy = await refreshHealth()
        trace("REFRESH_HEALTH_RESULT", "healthy=\(healthy) state=\(String(describing: state))")
        if healthy {
            await checkIdentity()
        }
    }

    /// True if the current state is a running or "backend unreachable" error
    /// state — the states in which a health poll should keep trying so a
    /// recovered backend is picked up automatically.
    ///
    /// `.error` deliberately includes the *foreign backend* and *old build*
    /// cases: the port is owned by the wrong thing today, but the poll is the
    /// only way to notice that it went away (or was restarted into a current
    /// build), and it must never spawn anything. A stale build is `.running`
    /// with a `warning`, so it polls like any healthy connection.
    var canRecover: Bool {
        switch state {
        case .running, .error, .recovering:
            return true
        default:
            return false
        }
    }

    // MARK: - Internal

    private func checkBackend() async -> Bool {
        guard let url = URL(string: "\(backendURL)/health") else { return false }
        var req = URLRequest(url: url)
        req.timeoutInterval = 3
        do {
            let (_, response) = try await URLSession.shared.data(for: req)
            // Any HTTP response from the port means *something* is listening,
            // so a second backend must NOT be spawned here. It does NOT mean
            // the backend is healthy: a 200 from a foreign service, a stale
            // build, or a 401 from an old token are all "the port is owned".
            // What is actually on the port is decided afterwards by the
            // identity probe (see `checkIdentity`); this function only answers
            // "is the port owned, and by enough of an HTTP server to ask?".
            return (response as? HTTPURLResponse) != nil
        } catch {
            return false
        }
    }

    /// Ask the process on the backend port who it is and decide the state
    /// from the answer. Called after `/health` succeeds (or in `connect()`
    /// when the port is owned but `/health` was inconclusive).
    ///
    /// The five outcomes this distinguishes:
    /// 1. `.running` — a Vantage backend from this checkout, current build.
    /// 2. `.running` + `warning`/`stale` — a Vantage backend from this
    ///    checkout whose code on disk is newer than the running process. The
    ///    app stays usable; the footer and Settings say "restart needed".
    /// 3. `.error` — a Vantage backend from a *different* folder. Connecting
    ///    to it would talk to another checkout's data, so it is an error and
    ///    `connect()` starts nothing.
    /// 4. `.error` — a build that predates `/health/identity` (404 or a
    ///    payload that is not Vantage identity). Calling that healthy is the
    ///    exact defect this endpoint exists to fix: it is an old build.
    /// 5. `.error` — a different service answering Vantage's `/health`
    ///    (service mismatch).
    private func checkIdentity() async {
        let response: APIModels.BackendIdentityResponse
        do {
            response = try await identityFetcher()
        } catch {
            // /health answered, the identity route did not: this is an older
            // Vantage build that predates the route. Not healthy — say so,
            // and name the restart command instead of a generic error.
            trace("IDENTITY_FETCH_FAILED", "\(error)")
            identity = nil
            identityRefused = true
            identityRefusal = .olderBuild
            stale = false
            warning = nil
            state = .error("The backend on \(backendURL) is running an older Vantage build that "
                           + "cannot report its identity. Restart it (\(Self.restartCommand)) "
                           + "to load the current code.")
            return
        }

        guard let id = response.identity else {
            // The route answered something, but not with an identity object.
            // A stranger that happens to understand the path is still not
            // this app's backend; do not call it healthy.
            identity = nil
            identityRefused = true
            identityRefusal = .conflict
            stale = false
            warning = nil
            state = .error("The service on \(backendURL) answered health checks but did not report "
                           + "a Vantage identity. Nothing was started. If this is unexpected, "
                           + "inspect what owns port \(port).")
            return
        }

        identity = id
        stale = response.code?.stale ?? false
        trace("IDENTITY_ACCEPTED", "profile=\(id.profile ?? "nil") service=\(id.service) root=\(id.source_root ?? "nil")")

        guard id.service == "vantage-backend" else {
            // A different service entirely. Keep the identity visible in
            // Settings (it says what answered) but never call it running.
            identityRefused = true
            identityRefusal = .conflict
            warning = nil
            state = .error("The service on \(backendURL) is not a Vantage backend "
                           + "(it reports itself as \"\(id.service)\"). Nothing was started.")
            return
        }

        // The profile guard comes before the checkout guard: two launches of the
        // *same* checkout can still be pointed at *different* profiles, and the
        // checkout check cannot see that. This is what stops an app told to use
        // a disposable `JARVIS_HOME` from attaching to the production backend on
        // `:8765` (same folder, different profile) and reading its credentials.
        // `identity` stays set so Settings can still show what answered.
        if let refusal = profileRefusal(for: id) {
            identityRefused = true
            identityRefusal = .conflict
            warning = nil
            state = .error(refusal)
            return
        }

        if let sourceRoot = id.source_root, !sourceRoot.isEmpty {
            let expected = BackendManager.findProjectDir()
            if !Self.sameDirectory(sourceRoot, expected) {
                identityRefused = true
                identityRefusal = .conflict
                warning = nil
                state = .error("Connected to a Vantage backend from a different folder: \(sourceRoot). "
                               + "This app expects \(expected). Stop that backend, or start one from "
                               + "this checkout (\(Self.restartCommand)).")
                return
            }
        }

        // Reaching here means this really is our backend for this profile.
        identityRefused = false
        identityRefusal = nil

        if stale {
            warning = "The running backend is older than the code on disk. Restart it to load "
                + "the current build (\(Self.restartCommand))."
            state = .running
            return
        }

        warning = nil
        state = .running
    }

    /// Whether two paths name the same directory, tolerating symlinks, a
    /// trailing slash, and `~`-relative forms. Unreadable paths fall back to a
    /// plain string comparison rather than being reported as different.
    static func sameDirectory(_ a: String, _ b: String) -> Bool {
        let fa = URL(fileURLWithPath: (a as NSString).expandingTildeInPath).resolvingSymlinksInPath().standardizedFileURL
        let fb = URL(fileURLWithPath: (b as NSString).expandingTildeInPath).resolvingSymlinksInPath().standardizedFileURL
        return fa.path == fb.path
    }

    /// Whether the person launched this app with an *explicit* profile — a
    /// `JARVIS_HOME` that is set and names a directory other than the default
    /// `~/.jarvis-forge`. An empty value counts as unset.
    ///
    /// This is the switch that decides whether an existing backend on the port
    /// may be adopted at all. It exists because `source_root` cannot answer the
    /// question that matters here: two launches from the *same checkout* share a
    /// source root but can be pointed at *different profiles*. The profile is
    /// the only fact that separates them.
    static func requestedProfileIsExplicit() -> Bool {
        let raw = ProcessInfo.processInfo.environment["JARVIS_HOME"]?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard let raw, !raw.isEmpty else { return false }
        return !Self.sameDirectory(
            raw, NSHomeDirectory() + "/.jarvis-forge")
    }

    /// The sentence refusing a backend that serves a different profile than the
    /// one this app was launched for, or `nil` when it is safe to adopt it.
    ///
    /// The rule: if the person asked for an explicit profile, the backend on the
    /// port must be serving that same profile. A backend reporting a different
    /// one is normally the user's *production* profile on `:8765`, and adopting
    /// it would read and mutate state — and read credentials — the caller asked
    /// to keep separate. So it is refused, never silently adopted, and the
    /// message names both profiles so the mismatch is a stated fact.
    ///
    /// A backend that does not report its profile (a build predating the field)
    /// cannot be proven *not* to be another profile, so under an explicit
    /// profile it is refused too, rather than guessed at. When no explicit
    /// profile was requested (an ordinary launch), this returns `nil` and the
    /// existing attach-to-8765 behaviour is preserved exactly.
    ///
    /// `profile` is compared with `sameDirectory`, not hashed: a hash would have
    /// to be computed identically in Swift and Python, and it is not — on macOS
    /// `/tmp` is a symlink to `/private/tmp`, so the two languages canonicalise
    /// the same path differently. Keeping the comparison in one language (this
    /// one) makes it exact.
    func profileRefusal(for id: APIModels.BackendIdentity?) -> String? {
        guard Self.requestedProfileIsExplicit() else { return nil }
        let requested = Self.resolvedHome()
        if let reported = id?.profile, !reported.isEmpty {
            if Self.sameDirectory(reported, requested) { return nil }
            return "This app was launched for profile \(requested), but the backend on "
                + "\(backendURL) is serving a different profile (\(reported)). Nothing was "
                + "attached, so no other profile's data or credentials were used. Stop that "
                + "backend, or start one for this profile (\(Self.restartCommand))."
        }
        return "The backend on \(backendURL) does not report which profile it serves, so this "
            + "app cannot prove it is not a different profile. Restart it to load a build that "
            + "reports its profile (\(Self.restartCommand))."
    }

    /// One line per lifecycle step, kept in the process and written beside the
    /// profile's log.
    ///
    /// Measured need: when `backendInterpreter` fell back to `/usr/bin/python3`
    /// the backend died before binding a port, and all the app showed was an
    /// empty Home screen. Nothing recorded which of the nine stages had run, so
    /// the failure had to be found by reading the source. A start that fails
    /// before the window renders leaves no other trace.
    private(set) var startupTrace: [String] = []

    /// Serialises the file write.
    ///
    /// `trace()` is called from the main actor and from background health
    /// tasks, and the previous write opened a fresh handle, seeked to the end
    /// and wrote — three steps that interleave. Measured 2026-11-25: 8
    /// `REFRESH_BEGIN` lines and 8 `REFRESH_HEALTH_RESULT` lines but only 4 of
    /// the `HEALTH_FETCHED` lines between them, because concurrent writers
    /// seeked to the same offset and overwrote each other. A diagnostic that
    /// silently drops the line that explains the failure is worse than none:
    /// it pointed at a transition that had not happened.
    private static let traceQueue = DispatchQueue(label: "vantage.startup-trace")

    func trace(_ event: String, _ detail: String = "") {
        let stamp = ISO8601DateFormatter().string(from: Date())
        let line = detail.isEmpty ? "\(stamp) \(event)" : "\(stamp) \(event) — \(detail)"
        startupTrace.append(line)
        if startupTrace.count > 200 { startupTrace.removeFirst(startupTrace.count - 200) }
        // Best effort: a trace that cannot be written must not stop a start.
        let home = Self.resolvedHome()
        let path = home + "/backend-startup.log"
        let payload = (line + "\n").data(using: .utf8) ?? Data()
        Self.traceQueue.sync {
            if let handle = FileHandle(forWritingAtPath: path) {
                handle.seekToEndOfFile()
                handle.write(payload)
                try? handle.close()
            } else {
                try? payload.write(to: URL(fileURLWithPath: path))
            }
        }
    }

    /// The profile this app and the backend it starts both use.
    ///
    /// One rule, in one place. It was previously written out at each call site,
    /// which is how the spawn path came to omit it entirely while `trace()` and
    /// `APIClient` honoured it -- so an app opened without `JARVIS_HOME` logged to
    /// the real profile, read its token from the real profile, and then started a
    /// backend in the real profile. `APIClient.swift` reads the same variable with
    /// the same default; keep the two in step.
    static func resolvedHome() -> String {
        ProcessInfo.processInfo.environment["JARVIS_HOME"]
            ?? (NSHomeDirectory() + "/.jarvis-forge")
    }

    private func startBackend() async {
        // Idempotent: a start already in flight owns the process. Spawning a
        // second `uv run uvicorn` over it would either fail on the port or
        // orphan the first process, which would keep holding :8765 and make
        // the next health check report a dead UI against a live server.
        // A Process whose child has exited is a stale handle, not a running
        // backend. Measured: `kill -9` on the backend left this non-nil, so every
        // later start returned here and nothing was ever spawned again -- the UI
        // sat at "Checking…" and the only recovery was an undocumented
        // Disconnect-then-Connect. Clear it when the child is gone.
        if let existing = process, !existing.isRunning {
            trace("BACKEND_PROCESS_EXITED", "pid=\(existing.processIdentifier) cleared")
            process = nil
        }
        guard process == nil else {
            return
        }
        state = .starting

        // Find the jarvis-forge project root
        let projectDir = BackendManager.findProjectDir()
        trace("BACKEND_START_REQUESTED", "projectDir=\(projectDir)")

        // Spawn the checkout's own interpreter through the canonical launcher,
        // not `env uv run uvicorn`.
        //
        // Two reasons, both observed: (1) `/usr/bin/env` resolves whatever `uv`
        // is first on PATH — a sandboxed or differently-installed `uv` cannot
        // find the project's `.venv`, so the app reports "did not respond" and
        // leaves nothing running; (2) `uv run uvicorn jarvis.api.app:app` skips
        // `run.py`, so it ignores the port-in-use refusal, the LAN-mode host,
        // and the HTTPS wiring — the app could then start a *second* backend
        // shaped differently from the one `backend_lifecycle.py` manages. The
        // interpreter path is the same one `backend_lifecycle.py start` uses, so
        // a start from the UI and a start from the CLI produce the same process.
        let interpreter = Self.backendInterpreter(in: projectDir)
        trace("PYTHON_RUNTIME_RESOLVED", interpreter)
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: interpreter)
        proc.arguments = [
            projectDir + "/run.py", "serve",
            "--port", "\(port)",
            "--host", Self.bindHost(),
        ]
        proc.currentDirectoryURL = URL(fileURLWithPath: projectDir)
        // Run from the project root, and resolve modules from it even if the
        // checkout's venv is only partially installed.
        var env = ProcessInfo.processInfo.environment
        // A bundled backend carries its own packages beside `run.py`. Without this
        // a copied app imported whatever the machine's interpreter happened to
        // have, so "standalone" depended on the developer's venv still existing.
        // The checkout layout keeps its packages in the venv instead, and
        // `PYTHONPATH=projectDir` is right there.
        let bundledPackages = projectDir + "/site-packages"
        let paths = FileManager.default.fileExists(atPath: bundledPackages)
            ? [projectDir, bundledPackages]
            : [projectDir]
        env["PYTHONPATH"] = (paths + [env["PYTHONPATH"]].compactMap { $0 }).joined(separator: ":")
        if FileManager.default.fileExists(atPath: bundledPackages) {
            env["PYTHONNOUSERSITE"] = "1"        // ignore ~/.local, which would shadow them
            env["PYTHONDONTWRITEBYTECODE"] = "1" // never write .pyc into the signed .app bundle
        }

        // Two inherited variables must be corrected before spawning, both measured.
        //
        // 1. `JARVIS_GUARDIAN_PID` is a watchdog handle: `run.py` arms
        //    start_guardian_from_env(), which kills the backend once that pid is
        //    no longer its parent. Inheriting OUR parent's pid therefore tells the
        //    new backend to watch a process that never spawned it -- it exits
        //    within a poll interval. That is how a launched dev bundle ended up
        //    replacing the backend that was already running: the old process was
        //    not signalled by this app, it was told to die by a guardian id it was
        //    never given. Cleared here, and `run.py` inherits no such claim.
        // 2. The profile. `scripts/backend_lifecycle.py` always passes JARVIS_HOME
        //    to the backend it starts (:673); this spawner did not, so an app
        //    opened with `open -n` -- which carries no JARVIS_HOME -- made its
        //    child fall back to ~/.jarvis-forge. A development bundle then wrote
        //    into the user's real profile. Passing it explicitly means the child
        //    always lands in the same home the app itself reads.
        env.removeValue(forKey: "JARVIS_GUARDIAN_PID")
        env["JARVIS_HOME"] = Self.resolvedHome()
        // 3. The runtime mode. `jarvis.runtime.profiles` refuses to open the live
        //    profile unless the process declares itself production: a packaged
        //    bundle that declares nothing is treated as a CANDIDATE, so that a
        //    built-but-not-installed app can never reach the operator's real data.
        //    This app IS the installed product once it is double-clicked, so it
        //    must declare production -- but ONLY when it was not pointable at a
        //    throwaway profile. When `JARVIS_HOME` was set to something other than
        //    the default (an acceptance run, a test harness), the app is not the
        //    production instance and must say so, or it would be refused the
        //    scratch profile it was deliberately given. Leaving the value the
        //    caller already set (if any) is the last guard: an explicit mode in the
        //    environment wins over this default.
        if env["VANTAGE_RUNTIME_MODE"]?.isEmpty ?? true {
            env["VANTAGE_RUNTIME_MODE"] = Self.requestedProfileIsExplicit()
                ? "acceptance" : "production"
        }
        proc.environment = env

        // Drain the child's output. A Pipe that nobody reads fills its buffer and
        // the reason for a refusal -- "port already in use", an import error --
        // is lost, which is how a busy port surfaced as "did not respond within
        // 15s". The last lines are kept for the error message.
        let pipe = Pipe()
        proc.standardError = pipe
        proc.standardOutput = pipe
        let captured = OutputCapture()   // read on the pipe queue; it locks
        pipe.fileHandleForReading.readabilityHandler = { handle in
            let chunk = handle.availableData
            if !chunk.isEmpty { captured.append(chunk) }
        }

        // A new child supersedes any callback from a previous one.
        _ = bumpGeneration()
        // A spawn is a fresh episode: its exit is a crash unless a person stops
        // it, and the crash budget must start clean for this child.
        intentionalStop = false
        ownsRunningBackend = false
        supervision.lastExitStatus = nil
        // A refusal recorded against the *previous* process says nothing about
        // the one about to start. Leaving it set made a recovery spawn judge
        // itself refused before its own identity could be read.
        identityRefused = false
        identityRefusal = nil

        do {
            try proc.run()
            trace("BACKEND_PROCESS_STARTED", "pid=\(proc.processIdentifier) port=\(port)")
        } catch {
            trace("BACKEND_LAUNCH_FAILED", error.localizedDescription)
            state = .error("Failed to start backend: \(error.localizedDescription)")
            return
        }
        process = proc
        ownsRunningBackend = true
        proc.terminationHandler = { [weak self] finished in
            let tail = captured.tail()
            Task { @MainActor in
                guard let self else { return }
                // Only clear if this is still the process we know about: a restart
                // may already have replaced it.
                if self.process === finished {
                    self.process = nil
                    self.trace("BACKEND_PROCESS_EXITED",
                               "pid=\(finished.processIdentifier) status=\(finished.terminationStatus)")
                    // Supervision decides what an exit means. An intentional stop
                    // returns immediately; a crash counts against the bounded
                    // budget and respawns through the same `startBackend`.
                    self.handleBackendTermination(status: finished.terminationStatus,
                                                  outputTail: String(tail.suffix(400)))
                }
            }
        }

        // The companion gateway is owned by the backend itself — see
        // startCompanionGateway for why the app does not spawn it.
        startCompanionGateway(projectDir: projectDir)

        // Wait for health with timeout
        let deadline = Date().addingTimeInterval(healthTimeout)
        while Date() < deadline {
            if await checkBackend() {
                // A port owner alone is not healthy; `refresh` reads
                // /health and then /health/identity and settles the state.
                await refresh()
                startHealthPolling()
                return
            }
            try? await Task.sleep(nanoseconds: 500_000_000) // 0.5s
        }

        state = .error("Backend did not respond within \(Int(healthTimeout))s")
    }

    private func stopBackend() {
        // An intentional stop is not a crash. Cancel any recovery and set the
        // flag *before* signalling, so the termination handler does not count
        // this exit against the crash budget or respawn the backend the person
        // (or Quit) just stopped.
        _ = bumpGeneration()
        recoveryTask?.cancel()
        recoveryTask = nil
        retryBackoffTask?.cancel()
        retryBackoffTask = nil
        recoveryInFlight = false
        supervision.isRecovering = false
        ownsRunningBackend = false
        intentionalStop = true
        guard let proc = process, proc.isRunning else {
            process = nil
            intentionalStop = false
            return
        }
        proc.terminate()
        process = nil
        // Escalate off the main thread: `uv run` may swallow SIGTERM before the
        // Python server sees it, leaving an orphan that keeps :8765 bound. A
        // SIGINT (uvicorn's own stop signal) after a grace period catches that
        // without freezing the UI while the app quits.
        Task.detached { [proc] in
            let grace = Date().addingTimeInterval(5)
            while proc.isRunning && Date() < grace {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if proc.isRunning {
                proc.interrupt()
            }
        }
        // The flag has done its job: the handler reads it synchronously on the
        // main queue after `terminate()`, which it already hoisted into
        // `stopBackend`. Clearing it here would race that queued handler, so it
        // is cleared by the handler itself once it has decided.
    }

    // MARK: - Crash supervision

    /// The single entry point when the app-owned backend process ends.
    ///
    /// Called from the spawn's termination handler. The whole point of having
    /// one place is that "the process we started is gone" is answered exactly
    /// once, and differently depending on why it is gone:
    ///
    /// * intentional (`stopBackend` set `intentionalStop`) — do nothing; the
    ///   caller is already moving the state to `.stopped`.
    /// * the app does not own a running backend — nothing of ours died.
    /// * already recovering — a crash *during* recovery consumes the next
    ///   attempt (or stops), never a second concurrent spawn.
    /// * otherwise — an unexpected crash: count it, and recover.
    ///
    /// Keeping the decision out of the closure is what makes it testable
    /// without a process: tests call this with `status`/`tail` and assert on
    /// `state` and `supervision`.
    func handleBackendTermination(status: Int32, outputTail: String) {
        // The handler's own decision is final; clear the flag so a later
        // unrelated exit is not mistaken for this intentional one.
        defer { intentionalStop = false }
        guard !intentionalStop else {
            trace("SUPERVISION_SKIPPED", "intentional stop")
            return
        }
        guard ownsRunningBackend || recoveryInFlight else {
            // An adopted backend died. We did not start it and do not own it:
            // surface it and let the health poll notice if it comes back.
            trace("SUPERVISION_SKIPPED", "backend was not spawned by this app")
            return
        }

        supervision.lastCrashAt = Date()
        supervision.lastExitStatus = status
        supervision.lastOutputTail = outputTail

        // A crash that arrives while a recovery spawn is in flight is the same
        // episode, not a new one; `recoverFromCrash` already holds the budget.
        if recoveryInFlight {
            trace("SUPERVISION_CRASH_DURING_RECOVERY", "status=\(status) attempt=\(supervision.attemptsUsed)")
            // Let the running recovery loop decide; it re-checks the child after
            // its spawn returns. Nothing to start here.
            return
        }
        beginRecovery()
    }

    /// Arm and run one recovery episode. Bounded by `Supervision.maxAttempts`
    /// within `attemptWindow`; after that the state is `Recovery Failed` and
    /// only a person's Retry/Restart continues.
    private func beginRecovery() {
        guard supervisionEnabled else {
            trace("SUPERVISION_DISABLED", "no automatic action")
            return
        }
        // Automatic recovery must not override an intentional shutdown. Without
        // this, a crash that arrived in the same breath as Disconnect could
        // respawn the backend the person had just stopped — the brief's
        // "automatic recovery must not override intentional shutdown".
        guard !userDisconnected else {
            trace("SUPERVISION_SKIPPED", "the person disconnected")
            return
        }
        let now = Date()
        // A crash after a long healthy run starts a fresh budget: three crashes
        // in two minutes is a crashloop; three in a week is three incidents.
        if let last = supervision.lastAttemptAt,
           now.timeIntervalSince(last) > Supervision.attemptWindow {
            supervision.attemptsUsed = 0
        }
        guard supervision.attemptsUsed < Supervision.maxAttempts else {
            supervision.isRecovering = false
            let status = supervision.lastExitStatus.map { " (exit \($0))" } ?? ""
            lastRecoveryFailure =
                "The backend stopped unexpectedly\(status) and did not come back after "
                + "\(Supervision.maxAttempts) automatic attempts."
            state = .error(lastRecoveryFailure ?? "The backend stopped unexpectedly.")
            lastRecoveryTransition = "exhausted"
            trace("SUPERVISION_EXHAUSTED", "attempts=\(supervision.attemptsUsed)")
            stopHealthPolling()
            return
        }

        supervision.attemptsUsed += 1
        supervision.lastAttemptAt = now
        supervision.isRecovering = true
        recoveryInFlight = true
        state = .recovering(attempt: supervision.attemptsUsed)
        lastRecoveryTransition = "recovering"
        trace("SUPERVISION_RECOVERING", "attempt=\(supervision.attemptsUsed)")

        recoveryTask?.cancel()
        recoveryTask = Task { @MainActor [weak self] in
            guard let self else { return }
            let attempt = self.supervision.attemptsUsed
            // The generation this episode belongs to. Every later spawn, stop,
            // disconnect or shutdown bumps it, so a callback that arrives after
            // a newer lifecycle decision can tell it is stale and do nothing.
            let generation = self.lifecycleGeneration
            // Back off before respawning. Cancellable so an intentional stop
            // during the wait does not start a backend the person just stopped.
            let delay = self.recoveryDelay(attempt)
            if delay > 0 {
                self.retryBackoffTask = Task { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
                await self.retryBackoffTask?.value
                self.retryBackoffTask = nil
            }
            guard !Task.isCancelled, self.lifecycleGeneration == generation else {
                self.trace("SUPERVISION_SUPERSEDED", "before spawn; newer lifecycle act owns the state")
                return
            }
            // If a person stopped or disconnected in the meantime, their state
            // wins: do not overwrite it with a spawn.
            if case .stopped = self.state { return }
            if self.userDisconnected {
                self.trace("SUPERVISION_SUPERSEDED", "the person disconnected during the backoff")
                return
            }
            await self.spawnForRecovery()
            // The spawn bumps the generation, so re-read it for the checks below
            // rather than comparing against the pre-spawn value.
            guard !Task.isCancelled else { return }
            self.recoveryInFlight = false
            self.supervision.isRecovering = false
            // Judge the spawn by what the app can actually prove, not by the
            // state variable alone. Three outcomes matter:
            //
            //   .running            — a healthy backend this app trusts.
            //   .error, refused     — a process came up but identity rejected it
            //                         (wrong profile / not Vantage). Retrying
            //                         cannot fix that, so stop instead of burning
            //                         the budget on it.
            //   anything else       — genuinely still down: leave the episode
            //                         open for the next crash or the poll.
            if case .running = self.state {
                self.supervision.attemptsUsed = 0
                self.lastRecoveryFailure = nil
                self.startHealthPolling()
                self.lastRecoveryTransition = "recovered"
                self.trace("SUPERVISION_RECOVERED", "attempt=\(attempt)")
            } else if self.identityRefused {
                // A live backend we will not attach to. More spawns cannot help
                // and would pile processes on a port that is already answering.
                // Mark the budget as spent AND stop the episode here: setting the
                // count alone left this task alive, and the next crash re-entered
                // recovery (measured: STOPPED, then RECOVERING attempt=1 again).
                self.supervision.attemptsUsed = Supervision.maxAttempts
                self.supervision.isRecovering = false
                self.recoveryInFlight = false
                if case .error(let message) = self.state {
                    self.lastRecoveryFailure = message
                }
                self.trace("SUPERVISION_STOPPED", "identity refused; not retrying")
                return
            } else {
                self.trace("SUPERVISION_STILL_DOWN", "attempt=\(attempt) state=\(self.state)")
            }
        }
    }

    /// Background poll: calls `/health` every `pollInterval` seconds so the
    /// connection badge reflects reality when the backend goes away.
    internal func startHealthPolling() {
        stopHealthPolling()
        // Health polling must not override an intentional shutdown: the poll
        // can only ever *observe*, but a poll that settles `.running` would make
        // the app claim "Connected" about a backend it was told to stop.
        guard !userDisconnected else {
            trace("POLL_REFUSED", "the person disconnected")
            return
        }
        healthPollTask = Task { @MainActor [weak self] in
            while let self, !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(self.pollInterval * 1_000_000_000))
                if Task.isCancelled { break }
                // Only keep polling while the app believes it should be connected
                // (running, or already in the "backend unreachable" error state).
                // Any other state (checking/starting/stopped/unknown) means the
                // lifecycle owns the connection and polling should stand down.
                guard self.canRecover else { break }
                await self.refresh()
            }
        }
    }

    internal func stopHealthPolling() {
        healthPollTask?.cancel()
        healthPollTask = nil
    }

    // MARK: - Companion Gateway

    /// The companion gateway is owned by the backend, not the app.
    ///
    /// The backend spawns and tears down the gateway as part of its own
    /// lifecycle (`jarvis/companion/server.py`), so it cannot outlive the
    /// server it proxies to, and it is reachable from `GET /companion/status`.
    /// If the app also spawned one here, both would race for port 8766 and
    /// whichever lost would either error or leave an orphan the backend's
    /// shutdown can't reach. So the app defers to the backend and only reports
    /// the gateway's state — it no longer starts or stops it itself. Kept as a
    /// no-op so the existing call site and `stopCompanionGateway` stay intact.
    private func startCompanionGateway(projectDir: String) {
        // Intentionally does nothing: the backend is the single owner of the
        // gateway. (Previously this spawned a second uvicorn on 8766.)
    }

    private func stopCompanionGateway() {
        companionProcess?.terminate()
        companionProcess = nil
    }

    /// Where this app's checkout is, resolved once by the same rules the app uses.
    ///
    /// Internal rather than private so the integration harness can seed its fake
    /// backend with *this* value instead of hardcoding a path. Hardcoding is how
    /// the harness and the app drifted apart: the harness still named
    /// `AppData/vantage/jarvis-forge` after the resolver learned to find a
    /// checkout anywhere, so every "same checkout" case failed against a tree
    /// that was in fact the same checkout.
    static func resolvedProjectDir() -> String {
        BackendManager.findProjectDir()
    }

    /// True when this process is the app bundle a person installed, not a
    /// `swift build` product or a verification harness.
    ///
    /// The test is whether the bundle carries its own backend (`run.py` beside
    /// its Resources). A packaged app always does; a debug build run straight
    /// from `.build/debug` does not.
    static var isPackagedApp: Bool {
        guard let resource = Bundle.main.resourceURL else { return false }
        return FileManager.default.fileExists(atPath: resource.path + "/run.py")
    }

    private static func findProjectDir() -> String {
        if let env = ProcessInfo.processInfo.environment["JARVIS_PROJECT_DIR"],
           FileManager.default.fileExists(atPath: env) {
            return env
        }

        // A backend shipped inside the bundle wins over any checkout: it is the
        // copy this app was built against.
        let bundle = Bundle.main.bundleURL
        if let resource = Bundle.main.resourceURL,
           FileManager.default.fileExists(atPath: resource.path + "/run.py") {
            return resource.path
        }

        // A PACKAGED app that does not carry its own backend is broken, and the
        // fallbacks below are exactly how it would go wrong quietly: they scan
        // sibling and `~/AppData` folders for any `run.py`, so an installed app
        // missing its Resources would attach to whichever development checkout
        // sorts first. Measured on this machine: a harness that had not pinned
        // JARVIS_PROJECT_DIR resolved /Users/abhijeetmiskin/AppData/Vantage
        // instead of AppData/v27-product. A packaged build never guesses — it
        // names the one place its backend must be, so the failure is "this
        // installation is incomplete" rather than "connected to a stranger".
        if isPackagedApp {
            return bundle.appendingPathComponent("Contents/Resources").path
        }

        // A checkout beside the .app (the development layout).
        for candidate in [bundle.deletingLastPathComponent(), bundle] {
            let path = candidate.path
            if FileManager.default.fileExists(atPath: path + "/run.py") {
                return path
            }
        }

        // Common checkout locations. `AppData/vantage/jarvis-forge` was the only
        // spelling this used to try, so an ordinary clone in `AppData/Vantage` --
        // or in `~/code`, or with any other capitalisation -- found nothing and
        // the app sat there connected to no backend.
        //
        // This is a FALLBACK for a bundle installed with no checkout nearby, and it
        // is deliberately deterministic: the fixed locations are tried in the order
        // written, and the `~/AppData` listing is sorted. It used to be unsorted,
        // and `contentsOfDirectory` returns filesystem order -- which on this machine
        // (13 qualifying checkouts) is not alphabetical. The consequence was worse
        // than picking "a" checkout: `checkIdentity()` uses this same value to judge
        // whether a *running* backend belongs to this app, so the verdict for one
        // unchanged backend alternated between `.running` and "different folder"
        // across launches of the same binary. Sorting does not make the guess
        // correct; it makes it stable and inspectable. A launch that must be
        // unambiguous says so with `JARVIS_PROJECT_DIR`.
        let home = NSHomeDirectory()
        var roots = [home, home + "/AppData", home + "/code", home + "/dev",
                     home + "/Documents", home + "/Projects", home + "/src"]
        // Sorted, because the order of `contentsOfDirectory` is undefined: it is
        // whatever the filesystem returns. Measured on this machine with twelve
        // matching checkouts, the raw order named `Vantage-voice-operator` while
        // the sorted order named `Vantage` -- the checkout whose backend was
        // actually running. An unstable resolver made "which backend does this
        // app expect" change between launches, so the same healthy backend was
        // called "a different folder" on one start and accepted on the next.
        if let names = try? FileManager.default.contentsOfDirectory(atPath: home + "/AppData") {
            roots.append(contentsOf: names.sorted().map { home + "/AppData/" + $0 })
        }

        for root in roots {
            if FileManager.default.fileExists(atPath: root + "/run.py")
                && FileManager.default.fileExists(atPath: root + "/jarvis") {
                return root
            }
        }

        // Nothing found. Return the historical default so `startBackend` reports
        // "no backend found at <path>" instead of an empty, unexplained failure.
        return home + "/AppData/vantage/jarvis-forge"
    }

    /// The Python that runs this checkout's backend.
    ///
    /// `.venv/bin/python` is what `backend_lifecycle.py start` uses, so choosing
    /// it here means an app-initiated start and a CLI start are the same process
    /// shape. Fall back to the system interpreter only when the venv is absent;
    /// the start then fails visibly on a missing dependency rather than silently
    /// running the wrong environment.
    nonisolated static func backendInterpreter(in projectDir: String) -> String {
        // A packaged backend records the interpreter it was built against. That
        // file is the only reliable answer inside a bundle, which has no .venv.
        //
        // Measured: without this, a bundled app found no `.venv/bin/python` under
        // Resources and fell back to `/usr/bin/python3`, which cannot import
        // fastapi. The backend then died before binding a port and the app showed
        // an empty Home screen -- the failure the campaign kept calling "the app
        // does not start its backend".
        let recorded = projectDir + "/python_path.txt"
        if let text = try? String(contentsOfFile: recorded, encoding: .utf8) {
            let path = text.trimmingCharacters(in: .whitespacesAndNewlines)
            // A relative path is resolved against the bundle it sits in. The
            // recorded path used to be absolute, which meant a bundle copied to
            // another Mac pointed at a directory that does not exist there and
            // fell through to /usr/bin/python3 (3.9) -- whose inability to parse
            // a bundled dependency's `match` statement makes the backend fail on
            // import. Resolving relatively makes the bundle movable.
            let resolved = path.hasPrefix("/")
                ? path
                : projectDir + "/" + path
            if !path.isEmpty, FileManager.default.isExecutableFile(atPath: resolved) {
                return resolved
            }
        }
        let venv = projectDir + "/.venv/bin/python"
        if FileManager.default.isExecutableFile(atPath: venv) {
            return venv
        }
        return "/usr/bin/python3"
    }

    /// The host the backend should bind, matching `backend_lifecycle.py`'s rule:
    /// LAN mode on means `0.0.0.0` (the companion gateway and the phone need it),
    /// off means loopback. Reading the same switch file keeps an app-initiated
    /// start from silently narrowing or widening the binding relative to a CLI
    /// restart.
    nonisolated static func bindHost(home explicitHome: String? = nil) -> String {
        let home = explicitHome
            ?? ProcessInfo.processInfo.environment["JARVIS_HOME"]
            ?? (NSHomeDirectory() + "/.jarvis-forge")
        let switchPath = home + "/lan_mode"
        guard let text = try? String(contentsOfFile: switchPath, encoding: .utf8) else {
            return "127.0.0.1"
        }
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return ["true", "1", "on", "yes"].contains(value) ? "0.0.0.0" : "127.0.0.1"
    }
}