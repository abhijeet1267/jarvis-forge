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

    enum AccentPalette: String, CaseIterable, Identifiable {
        case gold      // Classic Aurora Gold (default)
        case cyan      // Ocean Cyan
        case emerald   // Emerald Grove
        case violet    // Royal Violet
        case amber     // Sunset Amber

        var id: String { rawValue }

        var title: String {
            switch self {
            case .gold: return "Classic Gold"
            case .cyan: return "Ocean Cyan"
            case .emerald: return "Emerald Grove"
            case .violet: return "Royal Violet"
            case .amber: return "Sunset Amber"
            }
        }

        var lightHex: String {
            switch self {
            case .gold: return "B89442"
            case .cyan: return "0284C7"
            case .emerald: return "059669"
            case .violet: return "7C3AED"
            case .amber: return "D97706"
            }
        }

        var darkHex: String {
            switch self {
            case .gold: return "D6B665"
            case .cyan: return "38BDF8"
            case .emerald: return "34D399"
            case .violet: return "A78BFA"
            case .amber: return "FBBF24"
            }
        }

        var pressedLightHex: String {
            switch self {
            case .gold: return "9C7C34"
            case .cyan: return "0369A1"
            case .emerald: return "047857"
            case .violet: return "6D28D9"
            case .amber: return "B45309"
            }
        }

        var pressedDarkHex: String {
            switch self {
            case .gold: return "C4A455"
            case .cyan: return "0EA5E9"
            case .emerald: return "10B981"
            case .violet: return "8B5CF6"
            case .amber: return "F59E0B"
            }
        }

        var softLightHex: String {
            switch self {
            case .gold: return "FAF4E5"
            case .cyan: return "E0F2FE"
            case .emerald: return "D1FAE5"
            case .violet: return "EDE9FE"
            case .amber: return "FEF3C7"
            }
        }

        var softDarkHex: String {
            switch self {
            case .gold: return "332C1C"
            case .cyan: return "132D3E"
            case .emerald: return "123228"
            case .violet: return "281E42"
            case .amber: return "382914"
            }
        }

        var swatchColor: Color {
            Color(nsColor: NSColor(hex: lightHex))
        }
    }

    nonisolated private static let key = "vantage.appearance.choice"
    nonisolated private static let accentKey = "vantage.appearance.accent"

    /// The stored preference, readable from anywhere including AppKit's colour
    /// resolution. The source of truth is the same `UserDefaults` key
    /// `select(_:)` writes, so a token and the scene's `preferredColorScheme`
    /// can never disagree. An unknown or absent value is Aurora — a fresh
    /// install on a dark-mode Mac must still show the designed interface.
    nonisolated static var storedChoice: Choice {
        Choice(rawValue: UserDefaults.standard.string(forKey: key) ?? "") ?? .aurora
    }

    nonisolated static var storedAccent: AccentPalette {
        AccentPalette(rawValue: UserDefaults.standard.string(forKey: accentKey) ?? "") ?? .gold
    }

    nonisolated static var prefersNeutralWhite: Bool { storedChoice == .classicWhite }

    /// An explicit override for motion, so a person can still the interface
    /// for reasons the system-wide setting does not express. `nil` means
    /// "follow macOS", which is what the theme already reads.
    private static let motionKey = "vantage.appearance.reduceMotion"

    @Published private(set) var choice: Choice
    @Published private(set) var accentPalette: AccentPalette
    /// `nil` follows `NSWorkspace`; otherwise it overrides it.
    @Published private(set) var reduceMotionOverride: Bool?

    private init() {
        let stored = UserDefaults.standard.string(forKey: Self.key) ?? ""
        // An unknown or absent value is Aurora, not the system: a fresh install
        // on a dark-mode Mac must still show the designed interface.
        choice = Choice(rawValue: stored) ?? .aurora
        let storedAcc = UserDefaults.standard.string(forKey: Self.accentKey) ?? ""
        accentPalette = AccentPalette(rawValue: storedAcc) ?? .gold
        if UserDefaults.standard.object(forKey: Self.motionKey) != nil {
            reduceMotionOverride = UserDefaults.standard.bool(forKey: Self.motionKey)
        }
    }

    /// What motion actually does right now: the override if one is set, else
    /// the system switch.
    var reduceMotion: Bool {
        reduceMotionOverride ?? NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }

    var motionIsFromSystem: Bool { reduceMotionOverride == nil }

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

    func selectAccent(_ palette: AccentPalette) {
        guard palette != self.accentPalette else { return }
        self.accentPalette = palette
        UserDefaults.standard.set(palette.rawValue, forKey: Self.accentKey)
    }

    /// `nil` returns to following macOS.
    func setReduceMotion(_ value: Bool?) {
        guard value != reduceMotionOverride else { return }
        reduceMotionOverride = value
        if let value {
            UserDefaults.standard.set(value, forKey: Self.motionKey)
        } else {
            UserDefaults.standard.removeObject(forKey: Self.motionKey)
        }
    }
}
