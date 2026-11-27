import SwiftUI

/// Where the app is, in a form that can be restored.
///
/// Back/Forward is not just "which screen": returning from an artifact to the
/// project that produced it, or from a memory to the conversation that stated
/// it, requires the *identifier* too — otherwise Back lands on the Artifacts
/// list and the person has to find the item again. The payload is the same
/// typed handoff `AppNavigation.Request` already carries, so a restored
/// location cannot be re-parsed into something different.
struct NavLocation: Equatable {
    var destination: NavItem
    var missionID: String? = nil
    var artifactID: String? = nil
    var captureID: UUID? = nil
    var flowID: UUID? = nil
    var prefill: String? = nil

    /// Two visits are "the same place" only when the destination *and* the
    /// focused item match. This is what stops a run of Back presses from
    /// appearing to do nothing: opening mission A then mission B is two
    /// locations, not one.
    static func == (lhs: NavLocation, rhs: NavLocation) -> Bool {
        lhs.destination == rhs.destination
            && lhs.missionID == rhs.missionID
            && lhs.artifactID == rhs.artifactID
            && lhs.captureID == rhs.captureID
            && lhs.flowID == rhs.flowID
            && lhs.prefill == rhs.prefill
    }
}

/// A bounded back/forward stack over `NavLocation`.
///
/// Rules this type exists to enforce:
/// * **Navigating to where you already are is not a history entry.** Otherwise
///   pressing a sidebar row twice fills the stack with duplicates and Back
///   looks broken.
/// * **A new navigation clears Forward**, which is the standard browser
///   contract and the one people expect from ⌘[ / ⌘].
/// * **The stack is bounded.** A long session clicking through screens must not
///   grow an unbounded array; 50 entries is deep enough to get back where you
///   were and small enough to stay flat in memory.
/// * **Applying a Back/Forward entry never pushes a new one** — that is the
///   loop this type exists to prevent.
@MainActor
final class NavigationHistory: ObservableObject {

    /// The app-wide stack. The menu bar's Back/Forward items are built by the
    /// scene, which cannot reach a view's `@StateObject`; they observe this
    /// instead so their enabled state follows the real history.
    ///
    /// Measured before this existed: the View menu's Back item stayed enabled
    /// after fifteen presses at the start of history. The command still fired
    /// and `goBack()` correctly refused, but a control that looks live and does
    /// nothing is the exact defect the brief names. `ContentView` drives this
    /// instance rather than one of its own, so there is a single stack.
    static let shared = NavigationHistory(initial: LastDestination.read() ?? .home)

    @Published private(set) var back: [NavLocation] = []
    @Published private(set) var forward: [NavLocation] = []
    @Published private(set) var current: NavLocation

    private let limit = 50

    init(initial: NavItem = .home) {
        current = NavLocation(destination: initial)
    }

    var canGoBack: Bool { !back.isEmpty }
    var canGoForward: Bool { !forward.isEmpty }

    /// Record a deliberate move. Returns false when the move was a no-op, so a
    /// caller can skip the animation it would otherwise run for nothing.
    @discardableResult
    func navigate(to location: NavLocation) -> Bool {
        guard location != current else { return false }
        back.append(current)
        if back.count > limit { back.removeFirst(back.count - limit) }
        // A fresh move invalidates the forward branch.
        forward.removeAll()
        current = location
        return true
    }

    /// Step back one entry. Returns the location to show, or nil at the start.
    func goBack() -> NavLocation? {
        guard let previous = back.popLast() else { return nil }
        forward.append(current)
        if forward.count > limit { forward.removeFirst(forward.count - limit) }
        current = previous
        return previous
    }

    /// Step forward one entry. Returns the location to show, or nil at the end.
    func goForward() -> NavLocation? {
        guard let next = forward.popLast() else { return nil }
        back.append(current)
        if back.count > limit { back.removeFirst(back.count - limit) }
        current = next
        return next
    }

    /// Adopt a location that arrived from somewhere other than the stack — a
    /// handoff from the palette, a mission opened by the backend. It is recorded
    /// like any other move, so Back returns to where the person actually was.
    @discardableResult
    func arrive(at location: NavLocation) -> Bool {
        navigate(to: location)
    }
}

// MARK: - Persistence of the last destination

/// Which screen the app was on when it closed.
///
/// Kept in UserDefaults rather than the backend: it is a window preference, not
/// shared state, and writing it to the server would make one Mac's navigation
/// move another's. Restoring it is deliberately narrow — only the destination
/// is remembered, never a focus payload, because an id from last week may no
/// longer exist and a screen told to focus a missing mission would show an
/// error on launch.
enum LastDestination {
    /// Where the saved destination lives.
    ///
    /// Inside the app this is the bundle's standard defaults. A verification run
    /// must not write there: `--verify-navigation` driven from the packaged
    /// binary shares `com.jarvisforge.vantage` with the installed app, so it
    /// would overwrite the *person's* saved screen (measured: a run left
    /// `codingWorkflow` where the app had `voiceOperator`). The override routes
    /// it to a throwaway suite instead, the same pattern `VANTAGE_SUPPORT_DIR`
    /// uses for the instance lock.
    private static func defaults() -> UserDefaults {
        guard let suite = ProcessInfo.processInfo.environment["VANTAGE_DEFAULTS_SUITE"],
              !suite.isEmpty,
              let scoped = UserDefaults(suiteName: suite) else {
            return .standard
        }
        return scoped
    }

    private static let key = "vantage.nav.lastDestination"

    static func read() -> NavItem? {
        guard let raw = defaults().string(forKey: key) else { return nil }
        return NavItem(rawValue: raw)
    }

    static func write(_ item: NavItem) {
        defaults().set(item.rawValue, forKey: key)
    }

    /// Remove the saved value, so `--verify-navigation` can prove the
    /// "nothing saved" case. Goes through the same scoped defaults as
    /// `read`/`write`, so a verification run can never delete the person's
    /// saved screen.
    static func clearForTesting() {
        defaults().removeObject(forKey: key)
    }
}

extension Notification.Name {
    /// Posted by the menu bar's Back item. A SwiftUI `CommandGroup` closure
    /// cannot reach `ContentView`'s history object, so the shortcut and the
    /// toolbar button meet here instead.
    static let vantageGoBack = Notification.Name("vantage.nav.back")
    static let vantageGoForward = Notification.Name("vantage.nav.forward")
    /// ⌘K. Opens the same palette the global hotkey opens; there is one search.
    static let vantageOpenSearch = Notification.Name("vantage.nav.search")
}
