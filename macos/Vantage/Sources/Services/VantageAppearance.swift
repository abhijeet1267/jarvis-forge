import SwiftUI
import AppKit

/// Which appearance the app runs in.
///
/// Aurora is designed light — porcelain and silver surfaces, graphite text,
/// classic gold accent. The palette also carries a dark set, but that is a
/// fallback for a person who asks for it, not the default. Measured before this
/// type existed: on a Mac set to Dark macOS, the app rendered completely dark,
/// because nothing ever stated a preference.
///
/// The choice is a real user preference (Settings → Appearance) and it persists
/// across launches. It is deliberately app-wide rather than per-window: one
/// window in Light and another in Dark would make the two disagree about what a
/// colour token means.
@MainActor
final class VantageAppearance: ObservableObject {

    static let shared = VantageAppearance()

    enum Choice: String, CaseIterable, Identifiable {
        case aurora          // Aurora Light — the designed default
        case classicWhite    // pure-white surfaces, no warm tint
        case dark            // the derived dark set, for people who want it
        case system          // follow macOS

        var id: String { rawValue }

        var title: String {
            switch self {
            case .aurora: return "Aurora Light"
            case .classicWhite: return "Classic White"
            case .dark: return "Dark"
            case .system: return "Follow System"
            }
        }

        var detail: String {
            switch self {
            case .aurora:
                return "Porcelain and silver with the classic gold accent. The designed appearance."
            case .classicWhite:
                return "Pure white surfaces with silver rules and the gold accent."
            case .dark:
                return "The derived dark set. Readable, but not the designed identity."
            case .system:
                return "Match whatever macOS is set to."
            }
        }

        /// What SwiftUI is told. `nil` means "no opinion", which is how the app
        /// follows the system.
        var scheme: ColorScheme? {
            switch self {
            case .aurora, .classicWhite: return .light
            case .dark: return .dark
            case .system: return nil
            }
        }
    }

    private static let key = "vantage.appearance.choice"

    @Published private(set) var choice: Choice

    private init() {
        let stored = UserDefaults.standard.string(forKey: Self.key) ?? ""
        // An unknown or absent value is Aurora, not the system: a fresh install
        // on a dark-mode Mac must still show the designed interface.
        choice = Choice(rawValue: stored) ?? .aurora
    }

    func select(_ choice: Choice) {
        guard choice != self.choice else { return }
        self.choice = choice
        UserDefaults.standard.set(choice.rawValue, forKey: Self.key)
        // AppKit-level appearance too, so menus, sheets and the About panel
        // match the window instead of half the app changing.
        NSApp.appearance = choice.scheme == .dark
            ? NSAppearance(named: .darkAqua)
            : choice.scheme == .light ? NSAppearance(named: .aqua) : nil
    }
}
