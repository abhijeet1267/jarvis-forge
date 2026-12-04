import SwiftUI
import AppKit

/// Vantage's visual language: **Aurora** — porcelain white, platinum silver and
/// classic gold, with restrained RGB accents reserved for live intelligence.
///
/// Light is the designed appearance. Every colour is a *dynamic* NSColor pair, so
/// the app still behaves in dark mode instead of forcing one scheme — the earlier
/// build pinned `.preferredColorScheme(.dark)`, which is why a light-first design
/// could never have shown. Dark values are derived, not invented per screen, so a
/// screen cannot drift into its own palette.
///
/// Rules this file exists to enforce:
/// - the identity is white / silver / gold — never dark blue or black surfaces;
/// - gold is the primary accent, and gold **text** uses the deep antique tone,
///   never pale gold on white (that fails contrast);
/// - RGB (violet / azure / emerald / rose / amber / crimson) appears only where
///   it *means* something — AI activity, processing, verified execution,
///   creativity, attention, error. It is never decoration;
/// - text hierarchy is three levels, not ad-hoc opacity values;
/// - spacing, radii and type sizes come from the scale, so screens line up
///   without guessing.
///
/// The token *names* (`accent`, `gold`, `warning`…) predate this palette and are
/// used by screens throughout the app. They are kept so the visual change does
/// not require touching 1,900 source files; only their values moved, and the
/// semantic Aurora names below are added for new work.
enum V {
    // MARK: - Surfaces

    /// Main application background — porcelain white.
    static var background: Color { Color(nsColor: .vBackground) }
    /// Main content surface — pure white.
    static var surface: Color { Color(nsColor: .vSurface) }
    /// Secondary surface — silver mist.
    static var surfaceAlt: Color { Color(nsColor: .vSurfaceAlt) }
    /// Sidebar — platinum white.
    static var sidebar: Color { Color(nsColor: .vSidebar) }
    /// Elevated card — pearl white.
    static var elevated: Color { Color(nsColor: .vElevated) }
    /// Selected row background — champagne cream.
    static var selected: Color { Color(nsColor: .vSelected) }

    // MARK: - Text

    /// Primary text — graphite.
    static var text: Color { Color(nsColor: .vText) }
    /// Secondary text — slate grey.
    static var textSecondary: Color { Color(nsColor: .vTextSecondary) }
    /// Muted information and metadata — steel grey.
    static var textTertiary: Color { Color(nsColor: .vTextTertiary) }
    /// Disabled text — muted silver.
    static var textDisabled: Color { Color(nsColor: .vTextDisabled) }

    // MARK: - Classic gold

    /// Primary accent — classic gold. Use for the single most important action
    /// on a screen, and for small emphasis borders. Not a large fill.
    static var accent: Color { Color(nsColor: .vAccent) }
    static var accentPressed: Color { Color(nsColor: .vAccentPressed) }
    /// Pale gold tint for fills behind gold text.
    static var accentSoft: Color { Color(nsColor: .vAccentSoft) }

    /// Premium highlight — champagne gold.
    static var gold: Color { Color(nsColor: .vGold) }
    /// Soft highlight — pale gold, for borders and hairlines.
    static var goldBorder: Color { Color(nsColor: .vGoldBorder) }
    /// Ivory gold background, for selected/emphasis surfaces.
    static var goldSoft: Color { Color(nsColor: .vGoldSoft) }
    /// Accessible gold **text** — deep antique gold. Gold-coloured body text on
    /// white must use this, not `gold` or `goldBorder`.
    static var goldText: Color { Color(nsColor: .vGoldText) }

    // MARK: - Lines and fills

    /// Border — soft silver.
    static var border: Color { Color(nsColor: .vBorder) }
    /// Stronger border — brushed silver.
    static var borderStrong: Color { Color(nsColor: .vBorderStrong) }
    static var divider: Color { Color(nsColor: .vDivider) }
    /// Subtle hover/quiet fill — silver mist at low weight.
    static var fill: Color { Color(nsColor: .vFill) }

    // MARK: - Status

    /// Verified execution / connected — emerald (RGB). Also the success colour.
    static var success: Color { Color(nsColor: .vEmerald) }
    static var successSoft: Color { Color(nsColor: .vEmeraldSoft) }
    /// Error — crimson (RGB).
    static var danger: Color { Color(nsColor: .vDanger) }
    static var dangerSoft: Color { Color(nsColor: .vDangerSoft) }
    /// Attention / caution — amber (RGB). Deliberately distinct from gold so a
    /// warning is never mistaken for brand emphasis.
    static var warning: Color { Color(nsColor: .vWarning) }
    static var warningSoft: Color { Color(nsColor: .vWarningSoft) }

    // MARK: - Semantic RGB accents
    //
    // These mean something. Use them for *live* state, never as surface colour.

    /// AI intelligence / reasoning activity.
    static var violet: Color { Color(nsColor: .vViolet) }
    static var violetSoft: Color { Color(nsColor: .vVioletSoft) }
    /// Active processing / in-flight work.
    static var azure: Color { Color(nsColor: .vAzure) }
    static var azureSoft: Color { Color(nsColor: .vAzureSoft) }
    /// Verified execution — aliases `success`.
    static var emerald: Color { Color(nsColor: .vEmerald) }
    static var emeraldSoft: Color { Color(nsColor: .vEmeraldSoft) }
    /// Creativity / generated artifacts.
    static var rose: Color { Color(nsColor: .vRose) }
    static var roseSoft: Color { Color(nsColor: .vRoseSoft) }
    /// Attention — aliases `warning`.
    static var amber: Color { Color(nsColor: .vWarning) }
    /// Error — aliases `danger`.
    static var crimson: Color { Color(nsColor: .vDanger) }
    /// Connected / live link — jade.
    static var jade: Color { Color(nsColor: .vJade) }

    // MARK: - Metrics

    enum Space {
        static let xxs: CGFloat = 2
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 24
        static let xxl: CGFloat = 32
        static let gutter: CGFloat = 28      // page side margin
        static let section: CGFloat = 24     // between sections
    }

    enum Radius {
        static let control: CGFloat = 7
        static let button: CGFloat = 9
        static let card: CGFloat = 12
        static let container: CGFloat = 16
        static let pill: CGFloat = 999
    }

    enum Font {
        static let heroTitle = SwiftUI.Font.system(size: 28, weight: .bold, design: .rounded)
        static let pageTitle = SwiftUI.Font.system(size: 25, weight: .bold, design: .rounded)
        static let metric = SwiftUI.Font.system(size: 22, weight: .bold, design: .rounded)
        static let sectionTitle = SwiftUI.Font.system(size: 13.5, weight: .semibold)
        static let cardTitle = SwiftUI.Font.system(size: 14, weight: .semibold)
        static let body = SwiftUI.Font.system(size: 13.5)
        static let message = SwiftUI.Font.system(size: 13.5)
        static let label = SwiftUI.Font.system(size: 12.5, weight: .semibold)
        static let caption = SwiftUI.Font.system(size: 11.5)
        static let mono = SwiftUI.Font.system(size: 11.5, design: .monospaced)
        /// Technical output, paths, ids, logs — monospaced and selectable.
        static let monoBody = SwiftUI.Font.system(size: 12.5, design: .monospaced)
    }

    // MARK: - Gradients

    /// Brand accent gradient for hero highlights, active badges and primary emblems.
    static var accentGradient: LinearGradient {
        LinearGradient(
            colors: [V.accent, V.violet.opacity(0.85)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    /// Subtle Aurora atmospheric wash for hero banners and feature headers.
    static var heroGlow: LinearGradient {
        LinearGradient(
            colors: [
                V.accent.opacity(0.12),
                V.violet.opacity(0.07),
                V.azure.opacity(0.06)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    enum Shadow {
        /// Cards sit on the page by border weight plus a clean subtle lift.
        static let card = Color.black.opacity(0.05)
        static let raised = Color.black.opacity(0.11)
    }

    // MARK: - Motion

    /// One place that decides whether motion runs.
    ///
    /// `NSWorkspace.accessibilityDisplayShouldReduceMotion` is the same switch
    /// System Settings exposes, so an accessibility user gets a still interface
    /// rather than a slower one. Callers pass this into `withAnimation`; the
    /// helpers below make the reduced case a no-op instead of a shortcut.
    static var motionAllowed: Bool {
        !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }

    /// Hover feedback — 80–120 ms is the design target; 0.12 keeps it responsive
    /// without looking abrupt.
    static let hover: Animation = .easeOut(duration: 0.12)
    /// Button interaction — 100–150 ms.
    static let press: Animation = .easeOut(duration: 0.13)
    /// Selection / navigation transition — 120–180 ms.
    static let quick: Animation = .easeOut(duration: 0.16)
    /// Panel expansion — 180–250 ms.
    static let standard: Animation = .easeInOut(duration: 0.22)
    /// Tactile spring for cards, badges and controls.
    static let spring: Animation = .spring(response: 0.28, dampingFraction: 0.76)
    /// Smooth spring for section and card entrances.
    static let smoothSpring: Animation = .spring(response: 0.38, dampingFraction: 0.82)
    /// Sidebar collapse.
    static let sidebarTransition: Animation = .easeInOut(duration: 0.2)

    static func animate<Result>(_ animation: Animation = quick,
                                _ body: () throws -> Result) rethrows -> Result {
        guard motionAllowed else { return try body() }
        return try withAnimation(animation, body)
    }
}

// MARK: - Dynamic colour definitions

extension NSColor {
    /// Resolves the light/dark/white choice **eagerly**, from the stored
    /// appearance preference.
    ///
    /// Two measured failures shaped this:
    ///
    /// 1. With `NSColor(name:dynamicProvider:)`, choosing Classic White moved
    ///    the checkmark and changed no pixel — the two captures were identical.
    ///    AppKit memoises a dynamic colour's value per appearance *impression*,
    ///    and both light themes share `.aqua`, so no new impression is ever made
    ///    and the first value wins for the life of the process. Dark appeared to
    ///    work only because it also changes `preferredColorScheme`.
    ///
    /// 2. Resolving eagerly against `NSApp.effectiveAppearance` is also wrong.
    ///    Measured: with the app's own preference set to Aurora Light on a
    ///    dark-mode Mac, the whole window rendered charcoal, because the app-wide
    ///    effective appearance is the *system's* and says nothing about the
    ///    per-window `.preferredColorScheme` the scene applies.
    ///
    /// So the single source of truth is the same stored preference that
    /// `preferredColorScheme` is derived from. Reading it here means the tokens
    /// and the scene can never disagree about which scheme is in force.
    fileprivate static func pair(light: String, dark: String,
                                 white: String? = nil) -> NSColor {
        switch VantageAppearance.storedChoice {        case .dark:
            return NSColor(hex: dark)
        case .classicWhite:
            // A real option in Settings → Appearance, so it has to actually
            // differ: the same structure with the warm porcelain taken out.
            return NSColor(hex: white ?? light)
        case .aurora, .system:
            // `.system` has no fixed palette of its own; follow the system,
            // which is what `preferredColorScheme(nil)` does for the scene.
            if VantageAppearance.storedChoice == .system,
               NSApp?.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua {
                return NSColor(hex: dark)
            }
            return NSColor(hex: light)
        }
    }

    // Surfaces — Aurora light values are the specification; dark values are
    // neutral charcoal derivatives (never navy, never pure black).
    //
    // The light values are **warm**: r ≥ g ≥ b on every one of them. The previous
    // set was cool-blue (b > r by 3–6), which is a different identity from the
    // white / silver / gold this file claims to be — measured from the values
    // themselves, not judged by eye. Lightness order and the separation between
    // levels are preserved, so nothing else had to move with them.
    //
    // The `white:` argument is Classic White: the same Aurora structure with
    // the warm porcelain cast removed, so the two light options are visibly
    // different rather than two names for one palette.
    static var vBackground: NSColor { pair(light: "FAF9F6", dark: "16171A", white: "FFFFFF") }
    static var vSurface: NSColor { pair(light: "FFFFFF", dark: "1D1E22", white: "FFFFFF") }
    static var vSurfaceAlt: NSColor { pair(light: "F0EEE9", dark: "23252A", white: "F1F2F4") }
    static var vSidebar: NSColor { pair(light: "F2F0EB", dark: "191A1E", white: "F5F6F8") }
    static var vElevated: NSColor { pair(light: "FDFCF9", dark: "22242A", white: "FFFFFF") }
    static var vSelected: NSColor { pair(light: "F8F1E3", dark: "2F2A1E", white: "FBF4E4") }

    // Text
    static var vText: NSColor { pair(light: "30343B", dark: "EDEEF1") }
    static var vTextSecondary: NSColor { pair(light: "5D6570", dark: "A8AEB8") }
    // Tertiary is metadata only (code-block captions, provenance badges), but it
    // still has to be readable: against the darkest light surface the warm
    // palette introduced it measured 3.6:1 at its old value. This clears 4.5:1
    // on all six light surfaces while staying distinguishable from secondary.
    static var vTextTertiary: NSColor { pair(light: "636B76", dark: "868D98") }
    static var vTextDisabled: NSColor { pair(light: "A0A7B0", dark: "5A6069") }

    // Classic gold (or user-selected vibrant accent palette)
    static var vAccent: NSColor {
        let p = VantageAppearance.storedAccent
        return p == .gold ? pair(light: "B89442", dark: "D6B665") : pair(light: p.lightHex, dark: p.darkHex)
    }
    static var vAccentPressed: NSColor {
        let p = VantageAppearance.storedAccent
        return p == .gold ? pair(light: "9C7C34", dark: "C4A455") : pair(light: p.pressedLightHex, dark: p.pressedDarkHex)
    }
    static var vAccentSoft: NSColor {
        let p = VantageAppearance.storedAccent
        return p == .gold ? pair(light: "FAF4E5", dark: "332C1C") : pair(light: p.softLightHex, dark: p.softDarkHex)
    }
    static var vGold: NSColor { pair(light: "D4AF37", dark: "E2C463") }
    static var vGoldBorder: NSColor { pair(light: "EBD9A6", dark: "4C4126") }
    static var vGoldSoft: NSColor { pair(light: "FAF4E5", dark: "2C2718") }
    // Deep antique gold: the only gold permitted as text on a light surface.
    static var vGoldText: NSColor { pair(light: "7D6024", dark: "E4C77E") }

    // Lines
    static var vBorder: NSColor { pair(light: "DDE2E8", dark: "33363C") }
    static var vBorderStrong: NSColor { pair(light: "C5CBD3", dark: "43474E") }
    static var vDivider: NSColor { pair(light: "E8ECF0", dark: "2B2E33") }
    static var vFill: NSColor { pair(light: "F2F4F7", dark: "26282D") }

    // Status
    static var vDanger: NSColor { pair(light: "C94C55", dark: "EC8089") }
    static var vDangerSoft: NSColor { pair(light: "FBECEC", dark: "3A2325") }
    static var vWarning: NSColor { pair(light: "CF9138", dark: "E3AE62") }
    static var vWarningSoft: NSColor { pair(light: "FBF2E3", dark: "38301F") }
    static var vEmerald: NSColor { pair(light: "2E9D78", dark: "4FC29B") }
    static var vEmeraldSoft: NSColor { pair(light: "E8F5F0", dark: "1D3730") }

    // Semantic RGB
    static var vViolet: NSColor { pair(light: "9271D6", dark: "AE93E6") }
    static var vVioletSoft: NSColor { pair(light: "F1ECFA", dark: "2B2440") }
    static var vAzure: NSColor { pair(light: "42A5DE", dark: "6CBEEA") }
    static var vAzureSoft: NSColor { pair(light: "EAF4FB", dark: "1C313E") }
    static var vRose: NSColor { pair(light: "DC7CA7", dark: "E89BBC") }
    static var vRoseSoft: NSColor { pair(light: "FBEDF3", dark: "3A2430") }
    static var vJade: NSColor { pair(light: "38A77D", dark: "56C096") }
}

extension NSColor {
    /// `#RRGGBB` or `RRGGBB`. A malformed value falls back to the text colour
    /// rather than crashing — a theme typo must not take the app down.
    convenience init(hex: String) {
        var value = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        if value.count == 3 { value = value.map { "\($0)\($0)" }.joined() }
        guard value.count == 6, let rgb = UInt32(value, radix: 16) else {
            self.init(calibratedWhite: 0.5, alpha: 1)
            return
        }
        self.init(
            srgbRed: CGFloat((rgb >> 16) & 0xFF) / 255,
            green: CGFloat((rgb >> 8) & 0xFF) / 255,
            blue: CGFloat(rgb & 0xFF) / 255,
            alpha: 1)
    }
}
